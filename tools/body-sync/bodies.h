// Which dead bodies to send, ask for and move. No game code in here: plugin.cpp feeds it what the game shows and
// tools/tests/test_body_sync.cpp plays both PCs against each other.
//
// Every dead actor has one owner, the PC Skyrim Together lets decide about it. The owner tells how the body came to
// rest; the other PC lays its own copy down the same way. Nobody else ever moves a body, so two PCs can't argue.
#pragma once

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <map>
#include <set>
#include <string>
#include <vector>

namespace bodies {

using Id = std::uint32_t;

struct Vec {
    float x = 0, y = 0, z = 0;
};
struct Quat {
    float x = 0, y = 0, z = 0, w = 1;
};
inline float Distance(const Vec& a, const Vec& b) {
    return std::sqrt((a.x - b.x) * (a.x - b.x) + (a.y - b.y) * (a.y - b.y) + (a.z - b.z) * (a.z - b.z));
}
inline bool Sane(const Vec& v) { return std::isfinite(v.x) && std::isfinite(v.y) && std::isfinite(v.z) &&
                                        std::fabs(v.x) < 1e7f && std::fabs(v.y) < 1e7f && std::fabs(v.z) < 1e7f; }

struct Part {  // one physics body of the ragdoll, in game units
    std::uint32_t name = 0;  // of the bone it belongs to, hashed
    Vec at;
    Quat turn;
};
using Pose = std::vector<Part>;

// Big and small letters count as the same: the game keeps the spelling of a name that it happened to load first, so
// "NPC L UpperArm" can be "NPC L Upperarm" on the other PC.
inline std::uint32_t Hash(const char* text) {  // FNV-1a
    std::uint32_t h = 2166136261u;
    for (; *text; ++text) {
        const unsigned char c = static_cast<unsigned char>(*text);
        h = (h ^ (c >= 'A' && c <= 'Z' ? c + 32u : c)) * 16777619u;
    }
    return h;
}

// Which actor a message is about. Actors placed in the world have the same id on both PCs. Spawned ones (FF......)
// don't, but Skyrim Together keeps their reference at the owner's position, so kind and place find them.
struct Who {
    Id id = 0, race = 0, space = 0;  // space: the interior cell or the worldspace
    Vec ref;
    bool Spawned() const { return id >> 24 == 0xFF; }
};

inline bool Good(const Part& p, const Vec& ref) {  // something a body can lie like; also false for what is no number
    const float length = std::sqrt(p.turn.x * p.turn.x + p.turn.y * p.turn.y + p.turn.z * p.turn.z + p.turn.w * p.turn.w);
    return Distance(p.at, ref) <= 20000 && length >= 0.9f && length <= 1.1f;
}

struct Body {  // a dead actor whose ragdoll is loaded here
    Who who;
    bool remote = false;  // the other PC owns it
    float speed = 0;      // of its fastest part, units a second
    Pose pose;
};

// How far the two poses are apart where they differ most; -1 when they are not of the same skeleton.
inline float Apart(const Pose& a, const Pose& b) {
    float most = -1;
    size_t found = 0;
    for (const Part& p : a)
        for (const Part& q : b)
            if (p.name == q.name) {
                most = (std::max)(most, Distance(p.at, q.at));
                ++found;
                break;
            }
    return found * 10 >= (std::max)(a.size(), b.size()) * 6 ? most : -1;  // a severed head may be missing on one side
}

// ---------------------------------------------------------------- messages

enum class Kind : std::uint8_t { Lies = 1, Ask = 2 };
struct Message {
    Kind kind = Kind::Ask;
    Who who;
    // Lies only
    Pose pose;
    bool rests = true;  // false: it was still moving, so this is only roughly where it is now
};
constexpr std::uint8_t kVersion = 1;
constexpr size_t kMostParts = 200;

inline std::string Pack(const Message& m) {
    std::string out;
    const size_t parts = (std::min)(m.pose.size(), kMostParts);
    auto put = [&out](const auto& v) { out.append(reinterpret_cast<const char*>(&v), sizeof(v)); };
    put(kVersion), put(m.kind), put(static_cast<std::uint8_t>(m.rests)), put(static_cast<std::uint8_t>(parts));
    put(m.who.id), put(m.who.race), put(m.who.space), put(m.who.ref);
    for (size_t i = 0; i < parts; i++) {
        const Part& p = m.pose[i];
        put(p.name), put(p.at);
        const float turn[] = {p.turn.x, p.turn.y, p.turn.z, p.turn.w};
        for (float f : turn) put(static_cast<std::int16_t>(std::lround((std::max)(-1.f, (std::min)(1.f, f)) * 32767)));
    }
    return out;
}

// False for anything that was not packed like that. A single part that makes no sense is left out, not the message.
inline bool Unpack(const void* data, size_t size, Message& m) {
    const char* at = static_cast<const char*>(data);
    const char* const end = at + size;
    bool good = true;
    auto get = [&](auto& v) {
        if (static_cast<size_t>(end - at) < sizeof(v)) { good = false; return; }
        std::memcpy(&v, at, sizeof(v));
        at += sizeof(v);
    };
    std::uint8_t version = 0, kind = 0, rests = 0, count = 0;
    get(version), get(kind), get(rests), get(count);
    if (!good || version != kVersion || (kind != 1 && kind != 2) || rests > 1 || count > kMostParts) return false;
    m.kind = static_cast<Kind>(kind);
    m.rests = rests != 0;
    get(m.who.id), get(m.who.race), get(m.who.space), get(m.who.ref);
    if (!good || !Sane(m.who.ref) || (m.kind == Kind::Lies) != (count > 0)) return false;
    m.pose.clear();
    for (; count > 0; --count) {
        Part p;
        std::int16_t turn[4] = {};
        get(p.name), get(p.at);
        for (auto& f : turn) get(f);
        if (!good) return false;
        p.turn = {turn[0] / 32767.f, turn[1] / 32767.f, turn[2] / 32767.f, turn[3] / 32767.f};
        if (!Good(p, m.who.ref)) continue;
        const float length = std::sqrt(p.turn.x * p.turn.x + p.turn.y * p.turn.y + p.turn.z * p.turn.z + p.turn.w * p.turn.w);
        p.turn = {p.turn.x / length, p.turn.y / length, p.turn.z / length, p.turn.w / length};
        m.pose.push_back(p);
    }
    if (m.kind == Kind::Lies && m.pose.empty()) return false;
    return at == end;
}

// ---------------------------------------------------------------- the rules

struct Rules {
    double quiet = 0.7;       // seconds without movement: it has come to rest
    double restless = 8;      // a body that never rests (water, a slope) is told as it is after this long
    float still = 15;         // units a second; below this a part counts as not moving
    float moved = 25;         // the owner tells again when a part came to rest this far from where it last said
    float differs = 30;       // a copy is only touched when a part is this far off, about 40 cm
    float drifted = 150;      // both of these for a body that is still moving: the copy drifts too, so close is enough
    double begin = 0.5;       // seconds after a copy died here before it may be moved (the ragdoll has to exist)
    double check = 2;         // seconds after moving a copy to look whether it stayed
    int tries = 3;            // times a copy is laid down for one message
    double ask[3] = {3, 5, 17};  // seconds before a copy nobody told about asks its owner, and asks again
    double keep = 30;         // seconds a message waits for its body to die or load here
    double keep_moving = 5;   // the same for a body that was still moving: old news is wrong news
    double refused = 5;       // seconds before the next try when nobody could be told
    float near_ = 64;         // a spawned actor's reference is at most this far from the owner's
    float same = 5;           // normally it is this close; further off, it may be another one that isn't here yet
};

class Game {  // what the rules need from the outside
public:
    virtual ~Game() = default;
    virtual bool Send(const Message&) = 0;               // false: nobody to tell
    virtual bool Place(const Body&, const Pose&) = 0;    // lay this PC's body down like that; false: don't try again
    virtual void Note(const Body&, const char*) = 0;     // for the log
    // A message found its body here, whose reference is this far from the sender's; or it found none (nullptr).
    virtual void Matched(const Message&, const Body*, float) {}
};

class Bodies {
public:
    explicit Bodies(Rules rules = {}) : r(rules) {}

    void Clear() { *this = Bodies(r); }
    size_t Known() const { return known.size(); }

    void Died(Id id) { died.insert(id); }  // seen alive here before: its owner tells without being asked

    void Receive(const Message& m, double now) {
        if (waiting.size() < 200) waiting.push_back({m, now + (m.rests ? r.keep : r.keep_moving)});
    }

    // Call a few times a second with every dead body that is loaded here, and with all other actors: news about one of
    // those is not for the dead body next to it.
    void Step(Game& game, const std::vector<Body>& dead, const std::vector<Body>& others, double now) {
        for (auto it = known.begin(); it != known.end();)  // unloaded or gone: start over when it comes back
            it = std::none_of(dead.begin(), dead.end(), [&](const Body& b) { return b.who.id == it->first; })
                     ? known.erase(it) : std::next(it);
        for (const Body& body : dead) {
            auto [it, fresh] = known.try_emplace(body.who.id);
            State& s = it->second;
            if (fresh || s.remote != body.remote) {  // new here, or it changed hands
                s = {};
                s.since = s.rested = s.moving = now;
                s.ask_at = now + r.ask[0];
                s.pause = r.restless;
                s.remote = body.remote;
                s.told = body.pose;
                if (died.erase(body.who.id)) s.tell = !body.remote;
            }
            if (body.speed > r.still) s.moving = now;
        }
        Read(game, dead, others, now);
        for (const Body& body : dead) {
            State& s = known[body.who.id];
            body.remote ? Copy(game, body, s, now) : Own(game, body, s, now);
        }
    }

private:
    struct State {
        bool remote = false;
        double since = 0;         // first seen dead here
        double moving = 0;        // last seen moving
        // the owner's side
        double rested = 0;        // last seen at rest
        double pause = 0;         // between two messages about a body that keeps moving; doubles
        bool tell = false;        // somebody should hear about it
        Pose told;                // where it lay when last told, or when first seen
        bool told_resting = true;
        double told_at = -1e9;
        // the other side
        Id owners = 0;            // what its owner calls it, once told; only news that fits as well replaces that
        float owners_off = 0;     // how far its reference was from the owner's then
        int asked = 0;
        double ask_at = 0;
        Pose target;              // where the owner says it lies; empty when there is nothing left to do
        bool target_rests = true;
        int placed = 0;
        double look = 0;
    };
    struct Waiting {
        Message m;
        double until;
    };

    bool Tell(Game& game, const Message& m, double now) {  // a refusal holds for every body, so nobody else tries either
        if (now < held) return false;
        if (game.Send(m)) return true;
        held = now + r.refused;
        return false;
    }

    void Own(Game& game, const Body& body, State& s, double now) {
        const bool rests = now - s.moving >= r.quiet;
        if (rests) s.rested = now, s.pause = r.restless;
        else if (now - s.rested < r.restless || (!s.tell && now - s.told_at < s.pause)) return;
        // where it came to rest is always worth telling after "still moving", whatever the other copies did meanwhile
        if (!s.tell && !(rests && !s.told_resting) && Apart(body.pose, s.told) <= (rests ? r.moved : r.drifted)) return;
        if (!Tell(game, {Kind::Lies, body.who, body.pose, rests}, now)) return;
        if (!rests) s.pause *= 2;
        s.tell = false;
        s.told = body.pose;
        s.told_resting = rests;
        s.told_at = now;
    }

    void Copy(Game& game, const Body& body, State& s, double now) {
        const bool sure = s.owners && s.owners_off <= r.same;  // else it may have been told about a neighbour: ask as well
        if (!sure && s.asked < 3 && now >= s.ask_at && Tell(game, {Kind::Ask, body.who, {}, true}, now)) {
            ++s.asked;
            if (s.asked < 3) s.ask_at = now + r.ask[s.asked];
        }
        if (s.target.empty() || now - s.since < r.begin || now < s.look) return;
        const float off = Apart(body.pose, s.target);
        const bool there = off >= 0 && off <= (s.target_rests ? r.differs : r.drifted);
        if (off < 0) game.Note(body, "has other bones here than on its owner's PC; left alone");
        else if (!there && s.placed >= r.tries) game.Note(body, "will not stay where its owner's lies; left alone");
        if (off < 0 || there || s.placed >= r.tries) {
            s.target.clear();
            return;
        }
        ++s.placed;
        s.look = now + r.check;
        // one that keeps moving will be elsewhere by the next look, and that is as it should be
        if (!game.Place(body, s.target) || !s.target_rests) s.target.clear();
    }

    void Read(Game& game, const std::vector<Body>& dead, const std::vector<Body>& others, double now) {
        for (auto w = waiting.begin(); w != waiting.end();) {
            const bool lies = w->m.kind == Kind::Lies;
            float off = 0;
            const Body* body = Find(dead, others, w->m.who, lies, off);
            if (body) {
                State& s = known[body->who.id];
                if (lies) {
                    s.owners = w->m.who.id, s.owners_off = off;
                    s.target = w->m.pose, s.target_rests = w->m.rests, s.placed = 0, s.look = 0;
                } else if (now - s.told_at > 3) {  // the question may have crossed the answer
                    s.tell = true;
                }
            }
            if (body || now > w->until) game.Matched(w->m, body, off);
            w = body || now > w->until ? waiting.erase(w) : std::next(w);
        }
    }

    // The dead body here that a message is about, or nullptr when it is not here, not dead yet or not clear.
    const Body* Find(const std::vector<Body>& dead, const std::vector<Body>& others, const Who& who, bool remote, float& off) {
        const Body* best = nullptr;
        off = 0;
        if (!who.Spawned()) {
            for (const Body& b : dead) if (b.who.id == who.id && b.remote == remote) best = &b;
            return best;
        }
        float nearest = r.near_;
        auto fits = [&](const Body& b) {
            return b.who.Spawned() && b.remote == remote && b.who.race == who.race && b.who.space == who.space &&
                   Distance(b.who.ref, who.ref) < nearest;
        };
        for (const Body& b : dead) {
            if (!fits(b)) continue;
            const float d = Distance(b.who.ref, who.ref);
            const State& s = known[b.who.id];
            if (remote && s.owners && s.owners != who.id && d > s.owners_off + r.same) continue;  // it has its own news
            best = &b, nearest = d;
        }
        for (const Body& b : others)
            if (fits(b)) best = nullptr, nearest = Distance(b.who.ref, who.ref);  // meant for that one: wait
        off = best ? nearest : 0;
        return best;
    }

    Rules r;
    std::map<Id, State> known;
    std::set<Id> died;
    std::vector<Waiting> waiting;
    double held = -1e9;  // nobody could be told: no more tries before this
};

}  // namespace bodies
