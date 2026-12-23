// Two (or three) pretend PCs with dead bodies, no game: does everybody end up with the bodies where the owner has
// them? tools/body_sync.py builds and runs this.
#include "../body-sync/bodies.h"

#include <cstdio>
#include <deque>
#include <functional>

using namespace bodies;

static int g_failed = 0, g_checks = 0;
#define CHECK(what)                                          \
    do {                                                     \
        ++g_checks;                                          \
        if (!(what)) {                                       \
            ++g_failed;                                      \
            printf("FAILED line %d: %s\n", __LINE__, #what); \
        }                                                    \
    } while (0)

static Pose Ragdoll(Vec at, int parts = 18, const char* kind = "NPC") {
    Pose pose;
    for (int i = 0; i < parts; i++) {
        const std::string name = std::string(kind) + " bone " + std::to_string(i);
        pose.push_back({Hash(name.c_str()), {at.x + i * 4.f, at.y, at.z + (i % 3) * 5.f}, {0, 0, 0.6f, 0.8f}});
    }
    return pose;
}

struct Pc;
struct Net {
    struct Mail { double at; Pc* to; std::string data; };
    std::vector<Pc*> pcs;
    std::deque<Mail> mail;
    double now = 100;
    bool up = true;
    int sent[3] = {}, tries = 0;
    size_t largest = 0;
    void Run(double seconds, const std::function<void()>& each = {});
};

struct Pc : Game {
    Net& net;
    Bodies bodies;
    std::vector<Body> here, others;  // dead bodies; and everybody else
    std::vector<std::string> notes;
    std::vector<Id> placed;
    std::vector<double> placed_at;
    int unmatched = 0;
    bool slips = false;   // bodies laid down here slide away again
    bool refuses = false; // the measuring mode: only looks
    explicit Pc(Net& n) : net(n) { n.pcs.push_back(this); }
    bool Send(const Message& m) override {
        ++net.tries;
        if (!net.up || net.pcs.size() < 2) return false;
        const std::string data = Pack(m);
        net.largest = (std::max)(net.largest, data.size());
        ++net.sent[static_cast<int>(m.kind)];
        for (Pc* pc : net.pcs)
            if (pc != this) net.mail.push_back({net.now + 0.15, pc, data});
        return true;
    }
    bool Place(const Body& body, const Pose& pose) override {
        CHECK(body.remote);  // an owner's body is never moved
        placed.push_back(body.who.id), placed_at.push_back(net.now);
        Body* mine = Get(body.who.id);
        CHECK(mine != nullptr);
        if (!mine || refuses) return false;
        mine->pose = pose;
        if (slips) for (Part& p : mine->pose) p.at.x += 100;
        return true;
    }
    void Note(const Body&, const char* text) override { notes.push_back(text); }
    void Matched(const Message& m, const Body* body, float) override {
        unmatched += body == nullptr;
        CHECK(!body || body->remote == (m.kind == Kind::Lies));  // news is for copies, questions are for owners
    }
    Body* Get(Id id) {
        for (Body& b : here) if (b.who.id == id) return &b;
        return nullptr;
    }
    Body& Die(Id id, Vec at, bool remote, Id race = 0x13746) {
        bodies.Died(id);
        return Add(id, at, remote, race);
    }
    Body& Add(Id id, Vec at, bool remote, Id race = 0x13746) {
        Body b;
        b.who = {id, race, 0x3C, {500, 500, 0}};
        b.remote = remote;
        b.pose = Ragdoll(at);
        here.push_back(b);
        return here.back();
    }
    void Live(Id id, Vec ref, bool remote) { others.push_back({{id, 0x13746, 0x3C, ref}, remote, 0, {}}); }
};

void Net::Run(double seconds, const std::function<void()>& each) {
    for (const double end = now + seconds; now < end; now += 0.2) {
        while (!mail.empty() && mail.front().at <= now) {
            Message m;
            CHECK(Unpack(mail.front().data.data(), mail.front().data.size(), m));
            mail.front().to->bodies.Receive(m, now);
            mail.pop_front();
        }
        if (each) each();
        for (Pc* pc : pcs) pc->bodies.Step(*pc, pc->here, pc->others, now);
    }
}
static float Off(Pc& a, Id ida, Pc& b, Id idb) { return Apart(a.Get(ida)->pose, b.Get(idb)->pose); }

static void AnNpcDies() {
    Net net;
    Pc owner(net), other(net);
    owner.Die(0x1A6A4, {500, 500, 10}, false), other.Die(0x1A6A4, {650, 420, 10}, true);
    CHECK(Off(owner, 0x1A6A4, other, 0x1A6A4) > 100);
    net.Run(3);
    CHECK(Off(owner, 0x1A6A4, other, 0x1A6A4) < 0.1f);
    CHECK(other.placed.size() == 1 && owner.placed.empty());
    CHECK(net.sent[1] == 1 && net.sent[2] == 0);  // one message for one death
    net.Run(120);
    CHECK(net.sent[1] == 1 && net.sent[2] == 0 && other.placed.size() == 1);  // and then silence
    CHECK(net.largest < 600);
}

static void SmallDifferencesAreLeftAlone() {
    Net net;
    Pc owner(net), other(net);
    owner.Die(0x1A6A4, {500, 500, 10}, false), other.Die(0x1A6A4, {520, 500, 10}, true);
    net.Run(60);
    CHECK(other.placed.empty() && net.sent[2] == 0);
}

static void SpawnedActorsHaveOtherIds() {
    Net net;
    Pc owner(net), other(net);
    // everything that is not meant comes first in the list, and lies where the right one would have to be
    other.Add(0xFF000A01, {900, 500, 10}, true, 0x999);                 // another creature with the owner's id
    other.Add(0xFF000C70, {900, 500, 10}, true).who.space = 0x9999;      // in another cell
    other.Add(0xFF000C71, {900, 500, 10}, true).who.ref = {530, 500, 0}; // the same kind, a little further away
    other.Add(0xFF000C72, {900, 500, 10}, false);                        // one this PC owns
    other.Add(0x000C73, {900, 500, 10}, true);                           // one that was placed in the world
    owner.Die(0xFF000A01, {500, 500, 10}, false), other.Die(0xFF000C77, {700, 500, 10}, true).who.ref = {501, 500, 0};
    net.Run(2.5);
    CHECK(Off(owner, 0xFF000A01, other, 0xFF000C77) < 0.1f && other.placed.size() == 1);
}

static void NothingLikeItIsNearby() {  // each of these alone would have been taken by mistake
    struct { Id race, space; Vec ref; } wrong[] = {{0x999, 0x3C, {500, 500, 0}}, {0x13746, 0x99, {500, 500, 0}},
                                                   {0x13746, 0x3C, {600, 500, 0}}, {0x13746, 0x3C, {500, 500, 300}}};
    for (const auto& w : wrong) {
        Net net;
        Pc owner(net), other(net);
        owner.Die(0xFF000A01, {500, 500, 10}, false);
        Body& b = other.Add(0xFF000C01, {900, 500, 10}, true, w.race);
        b.who.space = w.space, b.who.ref = w.ref;
        net.Run(60);
        CHECK(other.placed.empty() && other.unmatched == 1);
    }
}

// A body dies beside one that has long been dead, and here a little later or not at all: the old one is left alone.
static void NewsForANeighbour() {
    for (int here = 0; here < 3; here++) {
        Net net;
        Pc owner(net), other(net);
        owner.Die(0xFF000B00, {500, 500, 10}, false), other.Die(0xFF000111, {500, 500, 10}, true);
        net.Run(60);
        CHECK(other.placed.empty());
        if (here == 1) other.Live(0xFF000222, {541, 500, 0}, true);
        owner.Die(0xFF000A00, {650, 650, 10}, false).who.ref = {540, 500, 0};
        net.Run(3);
        CHECK(other.placed.empty());
        if (here) other.others.clear(), other.Die(0xFF000222, {900, 650, 10}, true).who.ref = {541, 500, 0};
        net.Run(60);
        CHECK(Off(owner, 0xFF000B00, other, 0xFF000111) < 0.1f);
        CHECK(!here || Off(owner, 0xFF000A00, other, 0xFF000222) < 0.1f);
    }
}

// The same, but the old one has not been told about yet. Alive next to it: the news waits for the right one. Not even
// loaded: the old one is mistaken for it, but asks for its own news as well, whether the right one turns up or not.
static void NewsForANeighbourBeforeItsOwn() {
    for (const int loaded : {1, 0, -1}) {
        Net net;
        Pc owner(net), other(net);
        owner.Add(0xFF000B00, {500, 500, 10}, false), other.Add(0xFF000111, {500, 500, 10}, true);
        if (loaded == 1) other.Live(0xFF000222, {541, 500, 0}, true);
        owner.Die(0xFF000A00, {650, 650, 10}, false).who.ref = {540, 500, 0};
        net.Run(2.5);
        CHECK(other.placed.size() == (loaded == 1 ? 0u : 1u));
        if (loaded >= 0) other.others.clear(), other.Die(0xFF000222, {900, 650, 10}, true).who.ref = {541, 500, 0};
        net.Run(60);
        CHECK(Off(owner, 0xFF000B00, other, 0xFF000111) < 0.1f);
        CHECK(loaded < 0 || Off(owner, 0xFF000A00, other, 0xFF000222) < 0.1f);
    }
}

static void BodiesThatLoadOneAfterTheOther() {  // the other player comes through the door after a fight
    for (const float apart : {40.f, 100.f})
        for (const int gap : {1, 2, 5, 20}) {
            Net net;
            Pc owner(net), other(net);
            for (int i = 0; i < 3; i++) owner.Die(0xFF000A00 + i, {540 + apart * i, 500 + 70.f * i, 10}, false).who.ref = {500 + apart * i, 500, 0};
            net.Run(10);
            int step = 0;
            net.Run(90, [&] {
                if (step % gap == 0 && step / gap < 3) {
                    const int i = step / gap;
                    other.Add(0xFF000B00 + i, {440 + apart * i, 500, 10}, true).who.ref = {500 + apart * i, 500, 0};
                }
                step++;
            });
            for (int i = 0; i < 3; i++) CHECK(Off(owner, 0xFF000A00 + i, other, 0xFF000B00 + i) < 0.1f);
        }
}

static void AnotherPlayerTakesOver() {  // the new owner calls the body something else and its reference is a hair off
    Net net;
    Pc owner(net), other(net), third(net);
    owner.Die(0xFF000A00, {500, 500, 10}, false), other.Die(0xFF000B00, {900, 500, 10}, true), third.Die(0xFF000C00, {100, 500, 10}, true);
    net.Run(5);
    owner.here.clear(), third.Get(0xFF000C00)->remote = false, third.Get(0xFF000C00)->who.ref = {502, 500, 0};
    net.Run(2);
    third.Get(0xFF000C00)->pose = Ragdoll({1500, 500, 10});
    net.Run(5);
    CHECK(Off(third, 0xFF000C00, other, 0xFF000B00) < 0.1f);
}

static void AHeapOfTheSameKind() {  // three wolves killed close together: each finds its own
    Net net;
    Pc owner(net), other(net);
    for (int i = 0; i < 3; i++) {
        const Vec ref{500 + 60.f * i, 500, 0};
        owner.Die(0xFF000001 + i, {400.f + 300 * i, 0, 0}, false), owner.here.back().who.ref = ref;
        other.Die(0xFF000019 - i, {900, 900, 0}, true), other.here.back().who.ref = {ref.x + 1, ref.y, 0};
    }
    net.Run(5);
    for (int i = 0; i < 3; i++) CHECK(Off(owner, 0xFF000001 + i, other, 0xFF000019 - i) < 0.1f);
}

static void TheOwnerWaitsUntilItRests() {
    Net net;
    Pc owner(net), other(net);
    owner.Die(1, {500, 500, 800}, false), other.Die(1, {900, 500, 10}, true);
    owner.Get(1)->speed = 400;
    net.Run(4, [&] { for (Part& p : owner.Get(1)->pose) p.at.z -= 20; });  // rolling down a hill
    CHECK(net.sent[1] == 0);
    owner.Get(1)->speed = 0;
    net.Run(2);
    CHECK(net.sent[1] == 1 && Off(owner, 1, other, 1) < 0.1f);
}

static void ABodyThatNeverRests() {  // bobbing in water
    Net net;
    Pc owner(net), other(net);
    owner.Die(1, {500, 500, 0}, false), other.Die(1, {900, 500, 0}, true);
    owner.Get(1)->speed = 60;
    net.Run(12);
    CHECK(net.sent[1] == 1 && Off(owner, 1, other, 1) < 0.1f);
    net.Run(60);
    CHECK(net.sent[1] == 1);
}

static void ABodyThatNeverRestsButThenDoes() {
    Net net;
    Pc owner(net), other(net);
    owner.Die(1, {500, 500, 0}, false), other.Die(1, {900, 500, 0}, true);
    owner.Get(1)->speed = 60;
    net.Run(12);
    other.Get(1)->pose = Ragdoll({560, 500, 0});  // the copy was moving as well, and ended up somewhere else
    owner.Get(1)->speed = 0;
    net.Run(3);
    CHECK(net.sent[1] == 2 && Off(owner, 1, other, 1) < 0.1f);
}

static void DownTheRiver() {  // both copies drift with the stream; the copy fell in further up or down
    for (const float v : {8.f, 16.f, 25.f, 40.f, 120.f})
        for (const float head : {-400.f, 60.f, 400.f}) {
            Net net;
            Pc owner(net), other(net);
            owner.Die(1, {500, 500, 0}, false).speed = v, other.Die(1, {500 + head, 500, 0}, true).speed = v;
            const float step = v * 0.2f;
            float last = 1e9f;
            int back = 0;
            net.Run(120, [&] {
                for (Pc* pc : {&owner, &other}) for (Part& p : pc->Get(1)->pose) p.at.x += step;
                back += other.Get(1)->pose[0].at.x < last - 5 && last < 1e8f;
                last = other.Get(1)->pose[0].at.x;
            });
            if (v < 15) continue;  // slow enough to count as lying still
            CHECK(other.placed.size() == (std::fabs(head) > 150 ? 1u : 0u) && back <= 1 && net.sent[1] <= 5);
            CHECK(Off(owner, 1, other, 1) < 150);
            for (Pc* pc : {&owner, &other}) pc->Get(1)->speed = 0;  // washed ashore
            net.Run(5);
            CHECK(Off(owner, 1, other, 1) <= 30);
        }
}

static void OldNewsOfAMovingBody() {  // it was still moving then, and dies here much later: where it was says nothing
    Net net;
    Pc owner(net), other(net);
    owner.Die(1, {500, 500, 0}, false).speed = 60;
    net.Run(9);
    CHECK(net.sent[1] == 1);
    net.Run(10, [&] { for (Part& p : owner.Get(1)->pose) p.at.x += 10; });
    other.Die(1, {2000, 500, 0}, true).speed = 60;
    net.Run(2.5);
    CHECK(other.placed.empty());
}

static void DraggedAwayLater() {
    Net net;
    Pc owner(net), other(net);
    owner.Die(1, {500, 500, 0}, false), other.Die(1, {500, 500, 0}, true);
    net.Run(5);
    owner.Get(1)->pose = Ragdoll({1500, 500, 0});
    net.Run(3);
    CHECK(net.sent[1] == 2 && Off(owner, 1, other, 1) < 0.1f);
    other.Get(1)->pose = Ragdoll({1800, 500, 0});  // the other player drags it: nobody pulls it back
    net.Run(60);
    CHECK(net.sent[1] == 2 && other.placed.size() == 1 && other.Get(1)->pose[0].at.x == 1800);
    owner.Get(1)->pose = Ragdoll({1515, 500, 0});  // nudged: not worth a word
    net.Run(5);
    CHECK(net.sent[1] == 2);
}

static void LoadedLater() {  // the other player walks up, or loads the cell again, after the death
    Net net;
    Pc owner(net), other(net);
    owner.Die(1, {500, 500, 0}, false);
    net.Run(60);
    CHECK(net.sent[1] == 1);
    other.Add(1, {900, 900, 0}, true);
    net.Run(5);
    CHECK(net.sent[2] == 1 && net.sent[1] == 2 && Off(owner, 1, other, 1) < 0.1f);
    other.here.clear();
    net.Run(10);
    other.Add(1, {0, 0, 0}, true);
    net.Run(5);
    CHECK(Off(owner, 1, other, 1) < 0.1f);
}

static void ToldBeforeItDiesHere() {
    Net net;
    Pc owner(net), other(net);
    owner.Die(1, {500, 500, 0}, false);
    net.Run(8);
    other.Die(1, {900, 900, 0}, true);
    net.Run(2);
    CHECK(net.sent[2] == 0 && Off(owner, 1, other, 1) < 0.1f);
}

static void NobodyAnswers() {
    Net net;
    Pc owner(net), other(net);
    other.Add(1, {0, 0, 0}, true);
    net.Run(300);
    CHECK(net.sent[2] == 3 && other.placed.empty());  // asks three times, then lets it be
}

static void OldCorpsesAreNotAnnounced() {  // walking into a dungeon full of bodies says nothing by itself
    Net net;
    Pc owner(net), other(net);
    for (Id i = 1; i < 40; i++) owner.Add(i, {i * 50.f, 0, 0}, false);
    net.Run(60);
    CHECK(net.sent[1] == 0);
}

static void OwnerLeaves() {
    Net net;
    Pc owner(net), other(net);
    owner.Die(1, {500, 500, 0}, false), other.Die(1, {900, 500, 0}, true);
    net.Run(3);
    owner.here.clear(), other.Get(1)->remote = false;  // now it is ours: we must not move it, only tell about it
    net.Run(30);
    CHECK(net.sent[1] == 1 && other.placed.size() == 1);
    owner.Add(1, {0, 0, 0}, true);  // and when they come back, they ask us
    net.Run(5);
    CHECK(Off(owner, 1, other, 1) < 0.1f && owner.placed.size() == 1);
}

static void NotBeforeTheRagdollExists() {
    Net net;
    Pc owner(net), other(net);
    owner.Die(1, {500, 500, 0}, false);
    net.Run(5);
    other.Die(1, {900, 500, 0}, true);
    const double at = net.now;
    net.Run(2);
    CHECK(other.placed.size() == 1 && other.placed_at[0] - at >= 0.45);
}

static void OnlyLooking() {
    Net net;
    Pc owner(net), other(net);
    other.refuses = true;
    owner.Die(1, {500, 500, 0}, false), other.Die(1, {900, 500, 0}, true);
    net.Run(60);
    CHECK(other.placed.size() == 1 && other.notes.empty() && other.Get(1)->pose[0].at.x == 900);
}

static void ItWillNotStay() {
    Net net;
    Pc owner(net), other(net);
    other.slips = true;
    owner.Die(1, {500, 500, 0}, false), other.Die(1, {900, 500, 0}, true);
    net.Run(120);
    CHECK(other.placed.size() == 3 && other.notes.size() == 1);  // gives up instead of fighting the physics
    for (size_t i = 1; i < other.placed_at.size(); i++) CHECK(other.placed_at[i] - other.placed_at[i - 1] > 1.9);  // no flicker
}

static void PlayingAlone() {
    Net net;
    Pc owner(net);
    for (Id i = 1; i <= 10; i++) owner.Die(i, {500, 500, 0}, false);
    net.Run(60);
    CHECK(net.tries <= 13);  // one every five seconds, however many bodies lie about
    Pc other(net);
    for (Id i = 1; i <= 10; i++) other.Add(i, {900, 500, 0}, true);
    net.Run(8);
    for (Id i = 1; i <= 10; i++) CHECK(Off(owner, i, other, i) < 0.1f);
}

static void TheConnectionIsLost() {  // a question nobody heard is asked again, not counted, and not three times at once
    Net net;
    Pc owner(net), other(net);
    owner.Add(1, {500, 500, 0}, false), other.Add(1, {900, 500, 0}, true);
    net.up = false;
    net.Run(60);
    CHECK(net.tries <= 13 && net.sent[2] == 0);
    net.up = true;
    net.Run(8);
    CHECK(net.sent[2] == 1 && Off(owner, 1, other, 1) < 0.1f);
}

static void ThreePlayers() {
    Net net;
    Pc a(net), b(net), c(net);
    a.Die(1, {500, 500, 0}, false), b.Die(1, {900, 500, 0}, true), c.Die(1, {100, 500, 0}, true);
    net.Run(3);
    CHECK(net.sent[1] == 1 && Off(a, 1, b, 1) < 0.1f && Off(a, 1, c, 1) < 0.1f);
    c.here.clear(), net.Run(1), c.Add(1, {0, 0, 0}, true);  // asks; the one who only has a copy as well keeps quiet
    net.Run(5);
    CHECK(net.sent[2] == 1 && net.sent[1] == 2 && Off(a, 1, c, 1) < 0.1f && b.placed.size() == 1);
}

static void SeveredHeadAndWrongSkeleton() {
    Net net;
    Pc owner(net), other(net);
    owner.Die(1, {500, 500, 0}, false), other.Die(1, {900, 500, 0}, true);
    owner.Get(1)->pose.pop_back();  // no head there
    owner.Die(2, {500, 500, 0}, false), other.Die(2, {900, 500, 0}, true);
    other.Get(2)->pose = Ragdoll({900, 500, 0}, 18, "Dragon");
    net.Run(10);
    CHECK(Off(owner, 1, other, 1) < 0.1f);
    CHECK(other.Get(2)->pose[0].at.x == 900 && other.notes.size() == 1);
    // half of the bones are the same: still another skeleton
    owner.Die(3, {500, 500, 0}, false), other.Die(3, {900, 500, 0}, true);
    for (size_t i = 0; i < 9; i++) other.Get(3)->pose[i].name++;
    net.Run(10);
    CHECK(other.Get(3)->pose[17].at.x == 900 + 17 * 4 && other.notes.size() == 2);
}

static void BoneNamesInOtherLetters() {
    CHECK(Hash("NPC L UpperArm [LUar]") == Hash("NPC L Upperarm [LUar]") && Hash("NPC L UpperArm") != Hash("NPC R UpperArm"));
    CHECK(Hash("@") != Hash("`") && Hash("[") != Hash("{"));  // only letters
}

static void Messages() {
    Message m{Kind::Lies, {0xFF000123, 0x13746, 0x3C, {-81234.5f, 12000.25f, -4000}}, Ragdoll({-81230, 12010, -4010}, 60), false}, back;
    const std::string data = Pack(m);
    CHECK(data.size() < 24 * 1024 && Unpack(data.data(), data.size(), back));
    CHECK(back.who.id == m.who.id && back.who.race == m.who.race && back.who.space == m.who.space && !back.rests);
    CHECK(back.pose.size() == 60 && Apart(back.pose, m.pose) < 0.001f && std::fabs(back.pose[5].turn.w - 0.8f) < 0.001f);
    for (size_t i = 0; i < data.size(); i++) CHECK(!Unpack(data.data(), i, back));  // cut short
    CHECK(!Unpack((data + "x").data(), data.size() + 1, back));
    std::string bad = data;
    bad[0] = 9;
    CHECK(!Unpack(bad.data(), bad.size(), back));  // another version of this mod
    const float nan = std::nanf(""), far_ = 90000, none[2] = {};
    bad = data;
    std::memcpy(&bad[16], &nan, 4);
    CHECK(!Unpack(bad.data(), bad.size(), back));  // a reference that is not a place
    // one part that is not a place, is miles away or has no rotation: the others still count
    struct { size_t at; const void* what; size_t size; } parts[] = {{4, &nan, 4}, {4, &far_, 4}, {16, none, 8}};
    for (const auto& part : parts) {
        bad = data;
        std::memcpy(&bad[28 + 24 * 7 + part.at], part.what, part.size);
        CHECK(Unpack(bad.data(), bad.size(), back) && back.pose.size() == 59 && Apart(back.pose, m.pose) < 0.001f);
        for (size_t i = 0; i < 60; i++) std::memcpy(&bad[28 + 24 * i + part.at], part.what, part.size);
        CHECK(!Unpack(bad.data(), bad.size(), back));
    }
    m.pose = Ragdoll({-81230, 12010, -4010}, 700);  // more than anything has
    const std::string huge = Pack(m);
    CHECK(Unpack(huge.data(), huge.size(), back) && back.pose.size() == 200);
    const std::string ask = Pack({Kind::Ask, m.who, {}, true});
    CHECK(Unpack(ask.data(), ask.size(), back) && back.kind == Kind::Ask && back.pose.empty());
}

int main() {
    AnNpcDies(), SmallDifferencesAreLeftAlone(), SpawnedActorsHaveOtherIds(), NothingLikeItIsNearby(), AHeapOfTheSameKind();
    NewsForANeighbour(), NewsForANeighbourBeforeItsOwn(), BodiesThatLoadOneAfterTheOther(), AnotherPlayerTakesOver();
    TheOwnerWaitsUntilItRests(), ABodyThatNeverRests(), ABodyThatNeverRestsButThenDoes(), DownTheRiver(), OldNewsOfAMovingBody();
    DraggedAwayLater(), LoadedLater(), ToldBeforeItDiesHere(), NotBeforeTheRagdollExists(), OnlyLooking();
    NobodyAnswers(), OldCorpsesAreNotAnnounced(), OwnerLeaves(), ItWillNotStay(), PlayingAlone(), TheConnectionIsLost();
    ThreePlayers(), SeveredHeadAndWrongSkeleton(), BoneNamesInOtherLetters(), Messages();
    printf("  rules: %d checks, %d failed\n", g_checks, g_failed);
    return g_failed != 0;
}
