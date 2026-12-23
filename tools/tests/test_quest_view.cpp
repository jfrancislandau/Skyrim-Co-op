// Tests what Co-op Quest View sends, when, and what it writes for the panel (tools/quest-view/quests.h). quest_view.py
// builds and runs it on every build; alone: python -I tools/quest_view.py --test
#include "../quest-view/quests.h"

using namespace questview;

static int g_failed = 0, g_checks = 0;
#define CHECK(what)                                          \
    do {                                                     \
        ++g_checks;                                          \
        if (!(what)) {                                       \
            ++g_failed;                                      \
            printf("FAILED line %d: %s\n", __LINE__, #what); \
        }                                                    \
    } while (0)

static bool Plain(const std::string& s) {
    return std::all_of(s.begin(), s.end(), [](char c) { return c >= 0x20 && c <= 0x7E; });
}

int main() {
    // text
    CHECK(Quote("Talk to the Jarl") == "\"Talk to the Jarl\"");
    CHECK(Quote("Say \"hi\" \\ now") == "\"Say \\\"hi\\\" \\\\ now\"");
    CHECK(Quote("  two\r\n lines\t ") == "\"two lines\"" && Quote("") == "\"\"");
    CHECK(Quote("</script>") == "\"\\u003c/script>\"");
    CHECK(Quote("J\xC3\xB6rrvaskr") == "\"J\\u00f6rrvaskr\"" && Quote("J\xF6rrvaskr") == "\"J\\u00f6rrvaskr\"");  // UTF-8, Windows-1252
    CHECK(Quote("Dragon\x92s") == "\"Dragon\\u2019s\"" && Quote("Dragon\xE2\x80\x99s") == "\"Dragon\\u2019s\"");
    CHECK(Quote("\xF0\x9F\x90\x89") == "\"\\ud83d\\udc09\"");
    CHECK(Quote("\xC3") == "\"\\u00c3\"" && Quote("\xED\xA0\x80") == "\"\\u00ed \\u20ac\"");  // cut off; half a pair
    CHECK(Quote(std::string(200, 'a')).size() == 202);
    CHECK(Quote(std::string(201, 'a')) == "\"" + std::string(199, 'a') + "\\u2026\"");

    // the message
    CHECK(Message({}) == R"({"v":1,"quests":[],"more":0})");
    const Quest storm = {"Before the Storm", 1, true, {"Talk to the Jarl of Whiterun"}}, bounty = {"", 6, false, {"Kill the giant", "Collect the bounty"}};
    CHECK(Message({storm}) == R"({"v":1,"quests":[{"n":"Before the Storm","t":1,"a":1,"o":["Talk to the Jarl of Whiterun"]}],"more":0})");
    CHECK(Message({bounty, storm}) == R"({"v":1,"quests":[{"n":"Before the Storm","t":1,"a":1,"o":["Talk to the Jarl of Whiterun"]},)"
                                      R"({"n":"","t":6,"a":0,"o":["Kill the giant","Collect the bounty"]}],"more":0})");
    std::vector<Quest> many;
    for (int i = 0; i < 60; i++) many.push_back({"Quest " + std::to_string(i), 8, i == 59, {"Do it"}});
    const std::string full = Message(many);
    CHECK(full.find("\"more\":20}") != std::string::npos && full.find("\"n\":\"Quest 59\"") < full.find("\"n\":\"Quest 0\""));
    CHECK(full.find("Quest 0") < full.find("Quest 1\"") && full.find("Quest 39") == std::string::npos);
    for (Quest& quest : many) quest.objectives.assign(20, std::string(500, '\xF6'));  // the worst case: 6 characters each
    const std::string huge = Message(many);
    CHECK(huge.size() < kMaxBytes + 100 && Plain(huge) && huge.find("\"more\":59}") != std::string::npos);

    // when to send
    Sharing sharing;
    CHECK(sharing.Due("a", 100));
    sharing.Sent("a", 100, true);
    CHECK(!sharing.Due("b", 101) && sharing.Due("b", 102) && !sharing.Due("a", 129) && sharing.Due("a", 130));
    sharing.SomeoneNew();
    CHECK(!sharing.Due("a", 101) && sharing.Due("a", 102));
    sharing.Sent("a", 102, true);
    CHECK(!sharing.Due("a", 104));
    sharing.Sent("b", 104, false);  // it didn't go out
    CHECK(!sharing.Due("b", 113) && sharing.Due("b", 114));
    sharing.Sent("b", 114, true), sharing.Offline();
    CHECK(sharing.Due("b", 115));

    // what the others sent
    using News = Peers::News;
    Peers peers;
    CHECK(peers.File(false) == "window.coopQuestData&&coopQuestData({\"n\":0,\"test\":0,\"peers\":[]});\n");
    const std::string a = Message({storm}), b = Message({bounty});
    CHECK(peers.Receive(7, "Anna", a) == News::SomeoneNew && peers.Receive(7, "Anna", a) == News::Nothing);
    CHECK(peers.File(true) == "window.coopQuestData&&coopQuestData({\"n\":1,\"test\":1,\"peers\":[{\"name\":\"Anna\",\"log\":\""
                              R"({\"v\":1,\"quests\":[{\"n\":\"Before the Storm\",\"t\":1,\"a\":1,\"o\":[\"Talk to the Jarl of Whiterun\"]}],\"more\":0})"
                              "\"}]});\n");
    CHECK(peers.Receive(7, "Anna", b) == News::Changed && peers.File(false).find("Before the Storm") == std::string::npos);
    CHECK(peers.Receive(9, "Bj\xF6rn", a) == News::SomeoneNew && peers.File(false).find(R"("name":"Bj\u00f6rn")") != std::string::npos);
    CHECK(peers.Receive(12, "Anna", a) == News::SomeoneNew);  // she came back
    CHECK(peers.File(false).find("Anna") == peers.File(false).rfind("Anna"));
    const std::string before = peers.File(false);
    CHECK(peers.Receive(7, "x", "") == News::Refused && peers.Receive(7, "x", "alert(1)") == News::Refused);
    CHECK(peers.Receive(7, "x", "{\n}") == News::Refused && peers.Receive(7, "x", "{\xE2\x80\xA8}") == News::Refused);
    CHECK(peers.Receive(7, "x", "{" + std::string(kMaxBytes + 1000, ' ') + "}") == News::Refused && peers.File(false) == before);
    const std::string code = "{\"});alert(1)}", quoted = "\"log\":\"{\\\"});alert(1)}\"";  // stays inside its quotes
    CHECK(peers.Receive(12, "Anna", code) == News::Changed && peers.File(false).find(quoted) != std::string::npos);
    CHECK(peers.Receive(7, "Zoe", huge) == News::SomeoneNew);
    for (int i = 0; i < 20; i++) peers.Receive(100 + i, "Player " + std::to_string(i), a);
    CHECK(peers.File(false).find("Player 11\"") == std::string::npos && peers.File(false).find("Player 12\"") != std::string::npos);
    CHECK(Plain(peers.File(false).substr(0, peers.File(false).size() - 1)));

    printf("  quests.h: %d checks, %d failed\n", g_checks, g_failed);
    return g_failed != 0;
}
