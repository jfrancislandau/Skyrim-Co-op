// When to put a dead body right, and the arithmetic for it. No game code in here: plugin.cpp feeds it what the game
// shows, and tools/tests/test_body_sync.cpp plays it through.
//
// Skyrim Together keeps a dead actor that another PC owns at that PC's place, but only the part you see. The solid part,
// which the crosshair needs, falls by itself here, so it can end up somewhere else, or never get into the world at all.
#pragma once

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <map>

namespace bodies {

struct Vec {
    float x = 0, y = 0, z = 0;
};
inline Vec operator+(const Vec& a, const Vec& b) { return {a.x + b.x, a.y + b.y, a.z + b.z}; }
inline Vec operator-(const Vec& a, const Vec& b) { return {a.x - b.x, a.y - b.y, a.z - b.z}; }
inline float Distance(const Vec& a, const Vec& b) {
    const Vec d = a - b;
    return std::sqrt(d.x * d.x + d.y * d.y + d.z * d.z);
}

struct Quat {
    float x = 0, y = 0, z = 0, w = 1;
};
inline Quat operator*(const Quat& a, const Quat& b) {
    return {a.w * b.x + a.x * b.w + a.y * b.z - a.z * b.y, a.w * b.y - a.x * b.z + a.y * b.w + a.z * b.x,
            a.w * b.z + a.x * b.y - a.y * b.x + a.z * b.w, a.w * b.w - a.x * b.x - a.y * b.y - a.z * b.z};
}
inline Quat Back(const Quat& q) { return {-q.x, -q.y, -q.z, q.w}; }
inline Vec Turned(const Quat& q, const Vec& v) {
    const Quat r = q * Quat{v.x, v.y, v.z, 0} * Back(q);
    return {r.x, r.y, r.z};
}
inline Quat FromMatrix(const float m[3][3]) {
    // the largest of the four is found first, so that nothing is divided by almost zero
    const float w = 1 + m[0][0] + m[1][1] + m[2][2], x = 1 + m[0][0] - m[1][1] - m[2][2],
                y = 1 - m[0][0] + m[1][1] - m[2][2], z = 1 - m[0][0] - m[1][1] + m[2][2];
    const float most = (std::max)({w, x, y, z}), k = 0.5f / std::sqrt((std::max)(most, 1e-6f));
    if (most == w) return {(m[2][1] - m[1][2]) * k, (m[0][2] - m[2][0]) * k, (m[1][0] - m[0][1]) * k, w * k};
    if (most == x) return {x * k, (m[0][1] + m[1][0]) * k, (m[0][2] + m[2][0]) * k, (m[2][1] - m[1][2]) * k};
    if (most == y) return {(m[0][1] + m[1][0]) * k, y * k, (m[1][2] + m[2][1]) * k, (m[0][2] - m[2][0]) * k};
    return {(m[0][2] + m[2][0]) * k, (m[1][2] + m[2][1]) * k, z * k, (m[1][0] - m[0][1]) * k};
}

struct Seat {  // where something is and how it is turned
    Vec at;
    Quat turn;
};
// The move that brings `from` to `to`, made by something else that hangs together with it.
inline Seat Along(const Seat& from, const Seat& to, const Seat& other) {
    const Quat turn = to.turn * Back(from.turn);
    return {to.at + Turned(turn, other.at - from.at), turn * other.turn};
}

// ---------------------------------------------------------------- when to do what

struct Corpse {  // a dead actor that another PC owns, as it is here now
    Vec ref;             // where Skyrim Together keeps it
    int parts = 0;       // of its ragdoll,
    int solid = 0;       // and how many of them are in the world, where things can touch them
    float apart = 0;     // between the solid middle of the body and the one you see
    float speed = 0;     // of its fastest part, units a second
    float worst = 0;     // like apart, for the part that is furthest off: the feet, when it lies the other way round
    float astray = 0;    // between the middle of the body you see and its reference: where it lies for its owner
    float turn = 0;      // of its reference, in radians
};

enum class Do {
    Nothing,
    MakeSolid,
    PutRight,   // to where it is seen, turned like that
    Shift,      // to where its middle is seen, turned as it is
    BringBack,  // to its reference, turned as it is
};

struct Rules {
    float moved = 5;      // a reference that moves less than this lies still,
    float turned = 0.1f;  // and one that turns less than this
    double still = 2;     // seconds it must lie still first: before that the body is falling for its owner too
    float apart = 30;     // seen and solid closer than this is normal: up to 22 for a skeever that lies right
    float worst = 60;     // and this for a single part; rests of a repair are up to 40
    int turns = 2;        // times it is turned. What is seen often turns along a moment later, so a third time never helped;
                          // after that only its middle counts, which is enough for the crosshair to find it
    float astray = 100;   // up to 22 is normal
    float quiet = 50;     // the solid part has come to rest, more or less
    double patience = 8;  // seconds to wait for that
    double pause = 2;     // after doing something; doubles each time, so nothing can go on and on
    double longest = 64;
};

class Corpses {
public:
    explicit Corpses(Rules rules = {}) : rules(rules) {}

    // Asked for every such corpse again and again; the answer is to be carried out at once.
    Do Look(std::uint32_t id, const Corpse& c, double now) {
        auto [it, fresh] = known.try_emplace(id);
        One& one = it->second;
        one.seen = now;
        if (fresh || Distance(c.ref, one.ref) > rules.moved || std::fabs(std::remainder(c.turn - one.turn, 6.2831853f)) > rules.turned)
            one.ref = c.ref, one.turn = c.turn, one.since = now;
        if (now - one.since < rules.still || now < one.next || c.parts == 0) return Do::Nothing;
        const bool turn = one.turns < rules.turns;
        const Do what = c.solid == 0 ? Do::MakeSolid
                        : c.apart > rules.apart || (turn && c.worst > rules.worst) ? (turn ? Do::PutRight : Do::Shift)
                        : c.astray > rules.astray ? Do::BringBack : Do::Nothing;
        if (what == Do::Nothing) return what;
        if (what != Do::MakeSolid && c.speed > rules.quiet && now - (std::max)(one.since, one.next) < rules.patience) return Do::Nothing;
        if (what == Do::PutRight) ++one.turns;
        one.pause = one.pause == 0 ? rules.pause : (std::min)(one.pause * 2, rules.longest);
        one.next = now + one.pause;
        return what;
    }
    // Those that weren't asked about any more (raised, unloaded, taken over by this PC) start afresh next time.
    void Forget(double now) {
        for (auto it = known.begin(); it != known.end();) it = it->second.seen < now ? known.erase(it) : std::next(it);
    }
    void Clear() { known.clear(); }

private:
    struct One {
        Vec ref;
        float turn = 0;
        double since = 0, seen = 0, next = 0, pause = 0;
        int turns = 0;
    };
    const Rules rules;
    std::map<std::uint32_t, One> known;
};

}  // namespace bodies
