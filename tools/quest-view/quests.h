// Co-op Quest View: what is sent to the other players, when, and what the panel reads. No game code in here, so
// tools/tests/test_quest_view.cpp can test all of it. plugin.cpp is the game side.
#pragma once

#include <algorithm>
#include <cstdint>
#include <cstdio>
#include <string>
#include <vector>

namespace questview {

struct Quest {
    std::string name;                     // as the game has it, placeholders already filled in
    int type = 0;                         // the game's quest type: 1 main quest, 6 miscellaneous, 8 side quest, ...
    bool tracked = false;                 // ticked in the journal
    std::vector<std::string> objectives;  // shown and not done yet, newest first
};

// One message carries at most 24 KB and is cut into chat-sized pieces on the way, so keep it well below that.
constexpr size_t kMaxQuests = 40, kMaxObjectives = 8, kMaxCharacters = 200, kMaxBytes = 12000;

// ---------------------------------------------------------------- text

// The game's text as code points. It is UTF-8, but some mods still ship Windows-1252.
inline std::u32string Decode(const std::string& text) {
    std::u32string out;
    const auto* s = reinterpret_cast<const unsigned char*>(text.data());
    const size_t size = text.size();
    for (size_t i = 0; i < size;) {
        const unsigned char c = s[i];
        const size_t length = c < 0x80 ? 1 : c >= 0xC2 && c < 0xE0 ? 2 : c >= 0xE0 && c < 0xF0 ? 3 : c >= 0xF0 && c < 0xF5 ? 4 : 0;
        char32_t code = length == 1 ? c : length == 2 ? c & 0x1F : length == 3 ? c & 0x0F : c & 0x07;
        bool good = length != 0 && i + length <= size;
        for (size_t k = 1; good && k < length; k++) {
            good = (s[i + k] & 0xC0) == 0x80;
            code = code << 6 | (s[i + k] & 0x3F);
        }
        good = good && !(length == 3 && (code < 0x800 || (code >= 0xD800 && code < 0xE000))) &&
               !(length == 4 && (code < 0x10000 || code > 0x10FFFF));
        if (!good) {  // not UTF-8 after all: read the whole text as Windows-1252
            static const char16_t high[] = u"\u20AC\u0081\u201A\u0192\u201E\u2026\u2020\u2021\u02C6\u2030\u0160\u2039\u0152\u008D\u017D\u008F"
                                           u"\u0090\u2018\u2019\u201C\u201D\u2022\u2013\u2014\u02DC\u2122\u0161\u203A\u0153\u009D\u017E\u0178";
            out.clear();
            for (size_t k = 0; k < size; k++) out += s[k] >= 0x80 && s[k] < 0xA0 ? static_cast<char32_t>(high[s[k] - 0x80]) : s[k];
            return out;
        }
        out += code;
        i += length;
    }
    return out;
}

// One line without stray spaces, not too long, as a JSON string in plain ASCII. A JSON string is a JavaScript string too.
inline std::string Quote(const std::string& text) {
    std::u32string clean;
    for (const char32_t c : Decode(text)) {
        const bool space = c <= 0x20 || (c >= 0x7F && c <= 0xA0);
        if (!space) clean += c;
        else if (!clean.empty() && clean.back() != U' ') clean += U' ';
    }
    if (clean.size() > kMaxCharacters) clean = clean.substr(0, kMaxCharacters - 1) + U'\u2026';
    while (!clean.empty() && clean.back() == U' ') clean.pop_back();
    std::string out = "\"";
    const auto unit = [&out](unsigned value) {
        char hex[8];
        snprintf(hex, sizeof(hex), "\\u%04x", value);
        out += hex;
    };
    for (const char32_t c : clean) {
        if (c >= 0x10000) unit(0xD800 + ((c - 0x10000) >> 10)), unit(0xDC00 + ((c - 0x10000) & 0x3FF));
        else if (c > 0x7E || c == U'<' || c == U'&') unit(static_cast<unsigned>(c));
        else if (c == U'"' || c == U'\\') out += '\\', out += static_cast<char>(c);
        else out += static_cast<char>(c);
    }
    return out + "\"";
}

// The message: {"v":1,"quests":[{"n":"Before the Storm","t":1,"a":1,"o":["Talk to the Jarl of Whiterun"]}],"more":0}
// "more" counts the quests that did not fit. Tracked quests go first, the rest stays newest first, as in the journal.
inline std::string Message(std::vector<Quest> quests) {
    std::stable_sort(quests.begin(), quests.end(), [](const Quest& a, const Quest& b) { return a.tracked && !b.tracked; });
    std::string list;
    size_t fitted = 0;
    for (; fitted < quests.size() && fitted < kMaxQuests; fitted++) {
        const Quest& quest = quests[fitted];
        std::string item = "{\"n\":" + Quote(quest.name) + ",\"t\":" + std::to_string(quest.type) +
                           ",\"a\":" + (quest.tracked ? "1" : "0") + ",\"o\":[";
        for (size_t i = 0; i < quest.objectives.size() && i < kMaxObjectives; i++)
            item += (i ? "," : "") + Quote(quest.objectives[i]);
        item += "]}";
        if (list.size() + item.size() > kMaxBytes) break;
        list += (list.empty() ? "" : ",") + item;
    }
    return "{\"v\":1,\"quests\":[" + list + "],\"more\":" + std::to_string(quests.size() - fitted) + "}";
}

// ---------------------------------------------------------------- when to send

// At once when something changed or someone new is there, and every half minute in case a message got lost.
class Sharing {
public:
    static constexpr double kGap = 2, kRepeat = 30, kRetry = 10;  // seconds

    bool Due(const std::string& message, double now) const {
        if (now < m_next) return false;
        return m_hello || message != m_sent || now >= m_repeat;
    }
    void Sent(const std::string& message, double now, bool arrived) {
        m_next = now + (arrived ? kGap : kRetry);
        if (!arrived) return;
        m_sent = message, m_repeat = now + kRepeat, m_hello = false;
    }
    void SomeoneNew() { m_hello = true; }
    void Offline() { *this = Sharing(); }  // the next connection starts afresh

private:
    std::string m_sent;
    double m_next = 0, m_repeat = 0;
    bool m_hello = false;
};

// ---------------------------------------------------------------- what the others sent

class Peers {
public:
    enum class News { Refused, Nothing, Changed, SomeoneNew };

    News Receive(uint64_t connection, const std::string& name, const std::string& message) {
        // Only what Message() can have written: it ends up in a script file
        const bool plain = std::all_of(message.begin(), message.end(), [](char c) { return c >= 0x20 && c <= 0x7E; });
        if (!plain || message.size() < 2 || message.size() > kMaxBytes + 1000 || message.front() != '{' || message.back() != '}')
            return News::Refused;
        for (Peer& peer : m_peers) {
            if (peer.connection != connection) continue;
            if (peer.message == message && peer.name == name) return News::Nothing;
            peer.name = name, peer.message = message, m_count++;
            return News::Changed;
        }
        // Whoever comes back does so on a new connection
        m_peers.erase(std::remove_if(m_peers.begin(), m_peers.end(), [&](const Peer& p) { return p.name == name; }), m_peers.end());
        if (m_peers.size() >= kMaxPeers) m_peers.erase(m_peers.begin());
        m_peers.push_back({connection, name, message});
        m_count++;
        return News::SomeoneNew;
    }

    // The file the panel (modlist/patches/str-quest-view/coop-quest-view.js) loads as a script. Every message goes in as a
    // quoted string, so another player's game can't put code in it. "n" changes whenever something in the file does.
    std::string File(bool test) const {
        std::string list;
        for (const Peer& peer : m_peers) {
            std::string message;
            for (const char c : peer.message) message += c == '"' || c == '\\' ? std::string("\\") + c : std::string(1, c);
            list += (list.empty() ? "" : ",") + ("{\"name\":" + Quote(peer.name) + ",\"log\":\"" + message + "\"}");
        }
        return "window.coopQuestData&&coopQuestData({\"n\":" + std::to_string(m_count) + ",\"test\":" + (test ? "1" : "0") +
               ",\"peers\":[" + list + "]});\n";
    }

private:
    static constexpr size_t kMaxPeers = 8;
    struct Peer {
        uint64_t connection;
        std::string name, message;
    };
    std::vector<Peer> m_peers;
    unsigned m_count = 0;
};

}  // namespace questview
