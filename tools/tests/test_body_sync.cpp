// The rules in tools/body-sync/bodies.h, played through without the game. tools/body_sync.py runs this on every build.
#include "../body-sync/bodies.h"

#include <cstdio>
#include <random>
#include <vector>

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

static bool Near(const Vec& a, const Vec& b, float by = 0.01f) { return Distance(a, b) <= by; }
static float Same(const Quat& a, const Quat& b) { return std::fabs(a.x * b.x + a.y * b.y + a.z * b.z + a.w * b.w); }  // 1: the same turn
static void Matrix(const Quat& q, float (&m)[3][3]) {  // its columns are where the axes go
    const Vec axes[] = {Turned(q, {1, 0, 0}), Turned(q, {0, 1, 0}), Turned(q, {0, 0, 1})};
    for (int c = 0; c < 3; c++) m[0][c] = axes[c].x, m[1][c] = axes[c].y, m[2][c] = axes[c].z;
}
static Quat Around(Vec axis, float degrees) {
    const float half = degrees / 57.29578f / 2, s = std::sin(half) / Distance(axis, {});
    return {axis.x * s, axis.y * s, axis.z * s, std::cos(half)};
}

static void Arithmetic() {
    CHECK(Near(Turned(Around({0, 0, 1}, 90), {1, 0, 0}), {0, 1, 0}));  // to the left, seen from above
    CHECK(Near(Turned(Around({0, 0, 1}, 90) * Around({1, 0, 0}, 90), {0, 1, 0}), {0, 0, 1}));  // the right one first
    std::mt19937 random(1);
    std::uniform_real_distribution<float> any(-1, 1);
    for (int i = 0; i < 500; i++) {
        // half turns are where a matrix gives a quaternion's large part in another place each time
        const Quat q = Around({any(random), any(random), any(random)}, i < 100 ? 180.f : 180 * any(random));
        float m[3][3];
        Matrix(q, m);
        CHECK(Same(FromMatrix(m), q) > 0.9999f);

        const Seat from{{any(random) * 9000, any(random) * 9000, 50}, q};
        const Seat to{{from.at.x + 200 * any(random), from.at.y, 80}, Around({any(random), 1, any(random)}, 170 * any(random))};
        const Seat hand{from.at + Vec{30 * any(random), 40, 5}, Around({1, any(random), 0}, 100)};
        const Seat foot{from.at + Vec{-20, 30 * any(random), -45}, Around({0, any(random), 1}, 60)};
        const Seat middle = Along(from, to, from), hand2 = Along(from, to, hand), foot2 = Along(from, to, foot);
        CHECK(Near(middle.at, to.at, 0.1f) && Same(middle.turn, to.turn) > 0.9999f);
        CHECK(std::fabs(Distance(hand2.at, foot2.at) - Distance(hand.at, foot.at)) < 0.1f);  // in one piece
        CHECK(Near(Turned(Back(to.turn), hand2.at - to.at), Turned(Back(from.turn), hand.at - from.at), 0.1f));
        CHECK(Same(Back(to.turn) * hand2.turn, Back(from.turn) * hand.turn) > 0.9999f);
    }
}

// Asks about one corpse five times a second, as the plugin does, and carries out nothing.
struct Watch {
    Corpses corpses;
    double now = 1000;
    std::vector<double> solid, right, shift, back;  // when it said what, in seconds since the start
    void For(double seconds, const Corpse& c, std::uint32_t id = 7) {
        for (const double end = now + seconds; now < end; now += 0.2) {
            const Do what = corpses.Look(id, c, now);
            if (what == Do::MakeSolid) solid.push_back(now - 1000);
            if (what == Do::PutRight) right.push_back(now - 1000);
            if (what == Do::Shift) shift.push_back(now - 1000);
            if (what == Do::BringBack) back.push_back(now - 1000);
            corpses.Forget(now);
        }
    }
    int Said() const { return int(solid.size() + right.size() + shift.size() + back.size()); }
};
static Corpse Lying(float apart, int solid = 18, float speed = 0) { return {{100, 200, 30}, 18, solid, apart, speed}; }

static void WhenToDoWhat() {
    { Watch w; w.For(3600, Lying(22)); CHECK(w.Said() == 0); }  // a skeever that lies right
    { Watch w; w.For(3600, Lying(29.9f)); CHECK(w.Said() == 0); }
    { Watch w; w.For(3600, {{100, 200, 30}, 18, 18, 8, 0, 59}); CHECK(w.Said() == 0); }
    { Watch w; w.For(3, {{100, 200, 30}, 18, 18, 8, 0, 61}); CHECK(w.right.size() == 1); }  // its middle fits, its feet don't
    {   // what is seen turns along each time: two goes in an hour, whatever the owner's body does meanwhile
        Watch w;
        Corpse turned{{100, 200, 30}, 18, 18, 8, 0, 130};
        for (int i = 0; i < 12; i++) turned.ref.x += 50 * (i % 3 == 0), w.For(300, turned);
        CHECK(w.right.size() == 2 && w.Said() == 2);
        turned.apart = 31, w.For(70, turned);  // but its middle must stay in reach
        CHECK(w.right.size() == 2 && w.shift.size() >= 1 && w.shift.size() == size_t(w.Said()) - 2);
    }
    {   // only turning it counts as a turn, and the pauses go on growing when the owner's body is moved
        Watch w;
        w.For(60, Lying(0, 0)), w.For(60, {{100, 200, 30}, 18, 18, 0, 0, 0, 410});
        CHECK(w.solid.size() > 3 && w.back.size() >= 1 && w.right.empty());
        w.For(130, Lying(197));
        CHECK(w.right.size() >= 2);
        const int said = w.Said();
        Corpse moved = Lying(197);
        for (int i = 0; i < 20; i++) moved.ref.x += 50, w.For(16, moved);
        CHECK(w.Said() - said >= 4 && w.Said() - said <= 6);  // 320 seconds, 64 between two
    }
    {   // the reference stays in its place but still turns: the owner's body rolls
        Watch w;
        Corpse c = Lying(150);
        for (int i = 0; i < 40; i++) c.turn = std::remainder(3 + 0.15f * i, 6.2831853f), w.For(0.4, c);
        CHECK(w.Said() == 0);
        w.For(2.5, c);
        CHECK(w.right.size() == 1);
        Watch still;  // a hair to either side of the turn where the number jumps
        for (int i = 0; i < 40; i++) c.turn = i % 2 ? 3.14f : -3.14f, still.For(0.4, c);
        CHECK(still.Said() >= 2);
    }
    { Watch w; w.For(3600, {{100, 200, 30}, 18, 18, 8, 0, 20, 99}); CHECK(w.Said() == 0); }
    { Watch w; w.For(3, {{100, 200, 30}, 18, 18, 0, 0, 0, 410}); CHECK(w.back.size() == 1 && w.Said() == 1); }  // both elsewhere
    { Watch w; w.For(3, {{100, 200, 30}, 18, 18, 0, 200, 0, 410}); CHECK(w.Said() == 0); }                    // and still rolling
    { Watch w; w.For(3, {{100, 200, 30}, 18, 18, 90, 0, 90, 410}); CHECK(w.right.size() == 1 && w.Said() == 1); }
    {   // the solid part is elsewhere, and stays there whatever is done: tried less and less often, never forgotten
        Watch w;
        w.For(3, Lying(197));
        CHECK(w.right.size() == 1 && w.right[0] >= 2 && w.right[0] < 2.5);
        w.For(3600, Lying(197));
        CHECK(w.solid.empty() && w.back.empty() && w.right.size() == 2 && w.shift.size() > 50 && w.shift.size() < 63);
        CHECK(w.right[1] - w.right[0] < 2.5 && w.shift[0] - w.right[1] > 3.5 && w.shift[0] - w.right[1] < 4.5);
        for (size_t i = 2; i < w.shift.size(); i++) CHECK(w.shift[i] - w.shift[i - 1] >= w.shift[i - 1] - w.shift[i - 2] - 0.3);
    }
    { Watch w; w.For(3, Lying(197)); w.For(600, Lying(4)); CHECK(w.right.size() == 1); }  // once was enough
    {   // the owner's body is still falling, so its place here still changes
        Watch w;
        for (int i = 0; i < 20; i++) w.For(0.4, {{100, 200, 900.f - 40 * i}, 18, 18, 300, 500});
        CHECK(w.Said() == 0);
        w.For(2.5, {{100, 200, 100}, 18, 18, 300, 0});
        CHECK(w.right.size() == 1);
    }
    { Watch w; for (int i = 0; i < 100; i++) w.For(0.2, {{100 + (i % 2) * 2.f, 200, 30}, 18, 18, 90, 0}); CHECK(w.Said() >= 3); }  // a tremble is no fall
    {   // the solid part rolls on: wait for it, but not for ever
        Watch w;
        w.For(6, Lying(150, 18, 300));
        CHECK(w.Said() == 0);
        w.For(1, Lying(150, 18, 10));
        CHECK(w.right.size() == 1);
        Watch river;
        river.For(12, Lying(150, 18, 300));
        CHECK(river.right.size() == 1);
    }
    {   // never got into the world: made solid, and put right if it then lies elsewhere
        Watch w;
        w.For(3, Lying(0, 0));
        CHECK(w.solid.size() == 1 && w.solid[0] >= 2 && w.right.empty());
        w.For(10, Lying(120));
        CHECK(w.solid.size() == 1 && w.right.size() >= 1);
        w.For(600, Lying(3));
        const int said = w.Said();
        w.For(600, Lying(3));
        CHECK(w.Said() == said);
    }
    { Watch w; w.For(60, Lying(0, 1)); CHECK(w.Said() == 0); }  // partly there is there
    { Watch w; w.For(60, {{0, 0, 0}, 0, 0, 0, 0}); CHECK(w.Said() == 0); }  // an ash pile, a ghost: no ragdoll at all
    {   // two corpses don't share anything; one that was away for a while starts afresh
        Watch w;
        w.For(60, Lying(197), 7);
        const size_t before = w.right.size();
        w.For(1.9, Lying(197), 8);  // asking about 8 only: 7 is unloaded
        CHECK(w.right.size() == before);
        w.For(0.5, Lying(197), 8);
        CHECK(w.right.size() == before + 1);
        w.For(1.9, Lying(197), 7);
        CHECK(w.right.size() == before + 1);
        w.For(0.5, Lying(197), 7);
        CHECK(w.right.size() == before + 2);
        w.corpses.Clear();
        w.For(1.9, Lying(197), 7);
        CHECK(w.right.size() == before + 2);
    }
}

int main() {
    Arithmetic();
    WhenToDoWhat();
    printf("  rules: %d checks, %d failed\n", g_checks, g_failed);
    return g_failed != 0;
}
