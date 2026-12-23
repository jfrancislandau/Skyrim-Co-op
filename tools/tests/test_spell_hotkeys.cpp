// Tests for tools/spell-hotkeys/hotkeys.h and window.h with a pretend game. Run: python -I tools/spell_hotkeys.py --test
// With a file name, it also writes a picture of the window (SVG) there: spell_hotkeys.py --picture FILE
#include "../spell-hotkeys/window.h"

#include <cstdio>
#include <set>
#include <vector>

using namespace hotkeys;

static int g_failed = 0, g_checks = 0;
#define CHECK(what)                                                   \
    do {                                                              \
        ++g_checks;                                                   \
        if (!(what)) {                                                \
            ++g_failed;                                               \
            printf("FAILED line %d: %s\n", __LINE__, #what);          \
        }                                                             \
    } while (0)

// The keys a Redragon M901P thumb grid can send: two are real mouse buttons, the rest type keys.
constexpr Key kMouse4 = 259, kMouse5 = 260, k1 = 0x02, k2 = 0x03, k9 = 0x0A, k0 = 0x0B, kNumPlus = 0x4E, kNumMinus = 0x4A;
constexpr FormId kFlames = 0x12FCD, kHealing = 0x12FCC, kFireball = 0x1C789, kFirebolt = 0x12FD0, kBlizzard = 0x7E8E4, kPower = 0xCDB70, kShout = 0x13E07, kSword = 0x12EB7;

// Casts like the game (measured in it): an attack button that is held charges the hand's spell for half a second;
// letting go before that cancels it. Then Flames and Healing flow until the release, and the others wait for it.
struct Pretend : Game {
    struct Caster {
        FormId holds = 0, casting = 0;
        Magic magic = Magic::Idle;
        double since = 0;
        bool down = false;
    };
    Place place = Place::Playing;
    FormId highlighted = 0;
    std::map<Key, std::string> controls{{k1, "Hotkey1"}, {k2, "Hotkey2"}, {0x4F, "Hotkey1"}};
    std::set<FormId> known{kFlames, kHealing, kFireball, kFirebolt, kBlizzard, kPower, kShout};
    std::vector<std::string> said, noted, cast;  // cast: "Fireball right"
    Caster hands[3];
    int equips = 0, cancelled = 0;
    double now = 0, magickaFrom = 0, drawnFrom = 0, slowEquip = 0, arrives = 0;
    double shoutHeld = 0;

    Caster& Of(Hand h) { return hands[static_cast<int>(h)]; }
    bool Flows(FormId f) { return f == kFlames || f == kHealing; }
    double Charge(FormId f) { return f == kBlizzard ? 3.0 : 0.5; }

    Place Where() override { return place; }
    std::string ControlOn(Key key) override { return controls.count(key) ? controls[key] : ""; }
    FormId Highlighted(Place) override { return highlighted; }
    Kind KindOf(FormId f) override {
        if (f == kFlames || f == kHealing || f == kFireball || f == kFirebolt) return Kind::Spell;
        if (f == kBlizzard) return Kind::TwoHandedSpell;
        if (f == kPower || f == kShout) return Kind::Voice;
        return Kind::NotMagic;
    }
    std::string NameOf(FormId f) override {
        switch (f) {
        case kFlames: return "Flames";
        case kHealing: return "Healing";
        case kFireball: return "Fireball";
        case kFirebolt: return "Firebolt";
        case kBlizzard: return "Blizzard";
        case kPower: return "Battle Cry";
        case kShout: return "Unrelenting Force";
        }
        return "that spell";
    }
    bool Knows(FormId f) override { return known.count(f) != 0; }
    bool Holds(FormId f, Hand h) override { return Of(h).holds == f && now >= arrives; }
    void Equip(FormId f, Hand h) override {
        ++equips, arrives = now + slowEquip;
        if (h != Hand::Voice) {
            CHECK(Of(h).magic == Magic::Idle);  // never under a running spell
            if (KindOf(f) == Kind::TwoHandedSpell || KindOf(Of(Hand::Right).holds) == Kind::TwoHandedSpell)
                Of(Hand::Left).holds = Of(Hand::Right).holds = 0;
        }
        Of(h).holds = f;
        if (KindOf(f) == Kind::TwoHandedSpell) Of(Hand::Left).holds = f;
    }
    Magic Casting(Hand h) override { return Of(h).magic; }
    void Attack(Hand h, bool pressed, double held) override {
        Caster& c = Of(h);
        CHECK(pressed ? c.down == (held > 0) : c.down);  // starts at 0, goes on, and ends only once
        CHECK(place == Place::Playing || !pressed);
        c.down = pressed;
        if (h == Hand::Voice) {
            if (!pressed) cast.push_back(NameOf(c.holds)), shoutHeld = held;
            return;
        }
        Caster& by = KindOf(c.holds) == Kind::TwoHandedSpell ? Of(Hand::Left) : c;  // the game uses the left caster
        if (pressed) {
            if (by.magic == Magic::Idle && now >= magickaFrom && now >= drawnFrom && c.holds)
                by.magic = Magic::Charging, by.since = now, by.casting = c.holds;
            return;
        }
        const char* side = KindOf(c.holds) == Kind::TwoHandedSpell ? " both" : h == Hand::Left ? " left" : " right";
        if (by.magic == Magic::Charging) ++cancelled;
        if (by.magic == Magic::Ready || by.magic == Magic::Flowing) cast.push_back(NameOf(by.casting) + side);
        by.magic = Magic::Idle;
    }
    void Say(const std::string& text) override { said.push_back(text); }
    void Note(const std::string& text) override { noted.push_back(text); }

    void Later(double seconds) {
        now += seconds;
        for (Caster& c : hands)
            if (c.magic == Magic::Charging && now - c.since >= Charge(c.casting) - 1e-9)
                c.magic = Flows(c.casting) ? Magic::Flowing : Magic::Ready;
    }
};

struct Session {
    Pretend game;
    Hotkeys keys;
    std::map<Key, double> down;

    void Frame() { game.Later(0.02), keys.OnFrame(game, game.now); }
    void Wait(double seconds) {
        for (const double end = game.now + seconds; game.now < end;) {
            for (auto& d : down) keys.OnButton(game, {d.first, true, float(game.now - d.second + 0.02)});
            Frame();
        }
    }
    bool Down(Key k) { down[k] = game.now; const bool ours = keys.OnButton(game, {k, true, 0.0f}); Frame(); return ours; }
    bool Up(Key k) {
        const double since = down[k];
        down.erase(k);
        const bool ours = keys.OnButton(game, {k, false, float(game.now - since + 0.02)});
        Frame();
        return ours;
    }
    void Tap(Key k) { Down(k), Wait(0.08), Up(k); }
    std::string Cast() {  // everything cast since the last time
        std::string all;
        for (const std::string& c : game.cast) all += (all.empty() ? "" : ", ") + c;
        game.cast.clear();
        return all;
    }
    std::string TapAndWait(Key k, double seconds = 2) { Tap(k), Wait(seconds); return Cast(); }
    void PressInMenu(Key k, FormId f, Place menu = Place::MagicMenu) {
        game.place = menu, game.highlighted = f;
        Tap(k);
        game.place = Place::Playing;
    }
    void PutLeft(Key k, FormId f) { PressInMenu(k, f), PressInMenu(k, f); }
    std::string Label(FormId f) { return keys.LabelOf(game, f); }
};

static void BindEveryThumbButton() {
    Session s;
    for (Key k : {kMouse4, k2, Key(0x04), kMouse5, Key(0x06), Key(0x07), Key(0x08), Key(0x09), k9, k0, kNumPlus, kNumMinus}) {
        s.PressInMenu(k, kFlames);
        CHECK(s.keys.All().count(k) == 1);
        CHECK(s.game.noted.back() == "Flames is now on " + KeyName(k) + ", right hand");
    }
    CHECK(s.keys.All().size() == 12);
    CHECK(s.game.equips == 0 && s.game.cast.empty());  // the menu only sets keys
}

static void RightThenLeftThenOff() {
    Session s;
    CHECK(s.Label(kFlames) == "");
    s.PressInMenu(k2, kFlames);
    CHECK(s.Label(kFlames) == "  [2 right]");
    s.PressInMenu(k2, kFlames);
    CHECK(s.Label(kFlames) == "  [2 left]" && s.game.noted.back() == "Flames is now on 2, left hand");
    s.PressInMenu(kMouse4, kFlames);
    CHECK(s.Label(kFlames) == "  [2 left, Mouse 4 right]" && s.Label(kHealing) == "");
    s.PressInMenu(k2, kFlames);
    CHECK(s.Label(kFlames) == "  [Mouse 4 right]" && s.game.noted.back() == "2 is free again");
    CHECK(!s.Down(k2));
    s.PressInMenu(kMouse4, kHealing);  // another spell takes the key over, on the right again
    CHECK(s.Label(kFlames) == "" && s.Label(kHealing) == "  [Mouse 4 right]");
    for (FormId f : {kPower, kShout, kBlizzard}) {  // no side: on, off
        s.PressInMenu(k9, f);
        CHECK(s.Label(f) == "  [9]");
        s.PressInMenu(k9, f);
        CHECK(s.Label(f) == "" && s.game.noted.back() == "9 is free again");
    }
}

static void Labels() {
    CHECK(WithoutLabel("Flames") == "Flames" && WithoutLabel("Flames  [2 left]") == "Flames" && WithoutLabel("") == "");
    CHECK(WithoutLabel("Flames [mod]") == "Flames [mod]" && WithoutLabel("A  [b] c") == "A  [b] c");
}

static void ATapCasts() {
    Session s;
    s.PressInMenu(kMouse4, kFireball), s.PutLeft(k2, kFirebolt);
    CHECK(s.TapAndWait(kMouse4) == "Fireball right");  // not cancelled, though the key was up long before
    CHECK(s.TapAndWait(k2) == "Firebolt left");
    CHECK(s.game.equips == 2);
    CHECK(s.TapAndWait(kMouse4) == "Fireball right" && s.TapAndWait(k2) == "Firebolt left");
    CHECK(s.game.equips == 2 && s.game.cancelled == 0);  // each stays in its hand
}

static void HoldingHoldsTheSpell() {
    Session s;
    s.PressInMenu(k2, kFireball), s.PressInMenu(k9, kFlames);
    s.Down(k2), s.Wait(3);
    CHECK(s.Cast() == "" && s.game.Casting(Hand::Right) == Magic::Ready);  // aim as long as you like
    s.Up(k2), s.Wait(0.1);
    CHECK(s.Cast() == "Fireball right");
    s.Down(k9), s.Wait(4);
    CHECK(s.game.Casting(Hand::Right) == Magic::Flowing);
    s.Up(k9), s.Wait(0.1);
    CHECK(s.Cast() == "Flames right" && s.game.Casting(Hand::Right) == Magic::Idle);
    const double start = s.game.now;
    s.Tap(k9);
    while (s.game.cast.empty() && s.game.now < start + 5) s.Wait(0.02);
    CHECK(s.game.now - start > 1.05 && s.game.now - start < 1.4);  // a tap: charge, then a short burst
}

static void BothHandsAtOnce() {
    Session s;
    s.PressInMenu(kMouse4, kFlames), s.PutLeft(k2, kFireball);
    s.Down(kMouse4), s.Tap(k2), s.Wait(1.5);
    CHECK(s.Cast() == "Fireball left" && s.game.Casting(Hand::Right) == Magic::Flowing);
    s.Up(kMouse4), s.Wait(0.1);
    CHECK(s.Cast() == "Flames right" && s.game.cancelled == 0);
}

static void SameHandLastPressWins() {
    Session s;
    s.PressInMenu(kMouse4, kFireball), s.PressInMenu(k2, kFirebolt);
    s.Tap(kMouse4);
    CHECK(s.TapAndWait(k2) == "Firebolt right" && s.game.cancelled == 1);
    s.Down(kMouse4), s.Wait(1), s.Tap(k2);  // the first one was ready: it goes off, then the second
    s.Wait(2);
    CHECK(s.Cast() == "Fireball right, Firebolt right");
    s.Up(kMouse4), s.Wait(1);
    CHECK(s.Cast() == "");  // a late release of the first key changes nothing
    s.Tap(k2), s.Wait(0.1), s.Tap(k2);  // twice while it charges is one spell
    s.Wait(2);
    CHECK(s.Cast() == "Firebolt right");
}

static void TwoHandedSpells() {
    Session s;
    s.PressInMenu(k0, kBlizzard), s.PutLeft(k2, kFirebolt);
    CHECK(s.TapAndWait(k0, 4) == "Blizzard both" && s.game.equips == 1);
    CHECK(s.TapAndWait(k2) == "Firebolt left");
    s.Tap(k2);
    CHECK(s.TapAndWait(k0, 4) == "Blizzard both");  // the other hand's spell makes way
    s.Tap(k0), s.Wait(1);
    CHECK(s.TapAndWait(k2) == "Firebolt left");  // and the other way round
}

static void PowersAndShouts() {
    Session s;
    s.PressInMenu(k9, kShout), s.PressInMenu(k0, kPower);
    s.Down(k9), s.Up(k9), s.Wait(1);
    CHECK(s.Cast() == "Unrelenting Force" && s.game.shoutHeld >= kShortestShout && s.game.shoutHeld < 0.2);
    CHECK(s.TapAndWait(k0) == "Battle Cry");
    s.Down(k9), s.Wait(1.5), s.Up(k9), s.Wait(0.1);  // held: all three words
    CHECK(s.Cast() == "Unrelenting Force" && s.game.shoutHeld > 1.3);
}

static void HandsDownOrNoMagicka() {
    Session s;
    s.PressInMenu(k2, kFireball);
    s.game.drawnFrom = 1.7;  // raising the hands takes a while; the button stays down for it
    CHECK(s.TapAndWait(k2, 3) == "Fireball right");
    s.game.magickaFrom = 1e9;
    CHECK(s.TapAndWait(k2, 4) == "" && !s.game.Of(Hand::Right).down);  // gives up
    s.game.magickaFrom = 0;
    CHECK(s.TapAndWait(k2) == "Fireball right");
    s.Down(k2), s.Wait(1), s.game.Of(Hand::Right).magic = Magic::Idle, s.game.magickaFrom = 1e9;  // staggered
    s.Wait(1), s.Up(k2), s.Wait(0.1);
    CHECK(!s.game.Of(Hand::Right).down);
}

static void SlowToArrive() {
    Session s;
    s.PressInMenu(k2, kFireball);
    s.game.slowEquip = 0.3;
    CHECK(s.TapAndWait(k2) == "Fireball right");
    s.game.slowEquip = 100, s.game.Of(Hand::Right).holds = 0;  // never seen to arrive: press anyway
    CHECK(s.TapAndWait(k2) == "Fireball right");
}

static void OnlyOurKeysAreTaken() {
    Session s;
    CHECK(!s.Down(k2) && !s.Up(k2));  // nothing on it: the game's favorites hotkey works as before
    s.PressInMenu(k2, kFlames);
    CHECK(s.Down(k2) && s.keys.OnButton(s.game, {k2, true, 0.1f}) && s.Up(k2));  // every part of the press is ours
    CHECK(!s.Down(k1));
    for (Key k : {Key(0x10), Key(0x1C), Key(0x37), Key(0x3C), Key(0x9C), kMouse, kMouse + 1, kMouse + 2, kMouse + 8, kMouse + 9}) {
        s.PressInMenu(k, kHealing);  // Q, Enter, Num *, F2, Num Enter, left, right, middle, wheel up, wheel down
        CHECK(s.keys.All().size() == 1 && !s.Down(k));
    }
}

static void FavoritesMenu() {
    Session s;
    s.PressInMenu(k2, kFlames);
    s.PressInMenu(k2, kHealing, Place::FavoritesMenu);  // the game puts Healing on its own hotkey 2
    CHECK(s.keys.All().empty() && s.game.said.back() == "2 is a favorites hotkey again");
    const size_t said = s.game.said.size();
    s.PressInMenu(k1, kHealing, Place::FavoritesMenu);
    CHECK(s.keys.All().empty() && s.game.said.size() == said);  // never ours: say nothing
    s.PressInMenu(kMouse4, kHealing, Place::FavoritesMenu);
    CHECK(s.Label(kHealing) == "  [Mouse 4 right]");
    s.PressInMenu(k9, kSword, Place::FavoritesMenu);
    CHECK(s.keys.All().count(k9) == 0 && s.game.said.back() == "Only spells, powers and shouts can go on 9");
}

static void RefusesWhatItShould() {
    Session s;
    s.game.controls[kMouse4] = "Sprint";
    s.PressInMenu(kMouse4, kFlames);
    CHECK(s.keys.All().empty() && s.game.said.back() == "Mouse 4 is already Sprint: change that in Settings > Controls first");
    s.PressInMenu(kMouse5, 0);  // nothing highlighted
    s.game.known.erase(kHealing);
    s.PressInMenu(kMouse5, kHealing);  // someone else's spell in the active effects list
    s.PressInMenu(kMouse5, kFlames, Place::Elsewhere);
    CHECK(s.keys.All().empty());
}

static void ForgottenSpell() {
    Session s;
    s.PressInMenu(k9, kFlames);
    s.game.known.clear();
    CHECK(s.TapAndWait(k9) == "" && s.game.equips == 0 && s.game.said.back() == "You don't know Flames (9)");
}

static void MenusInBetween() {
    Session s;
    s.PressInMenu(kMouse4, kFireball);
    s.game.place = Place::Elsewhere;
    CHECK(!s.Down(kMouse4) && !s.Up(kMouse4));  // dialogue, console, search box: not ours
    s.Down(kMouse4);
    s.game.place = Place::Playing;
    s.Wait(1), s.Up(kMouse4), s.Wait(1);  // pressed in a menu, released in the game
    CHECK(s.Cast() == "" && s.game.equips == 0);
    s.Down(kMouse4), s.Wait(0.3);
    s.game.place = Place::Elsewhere;  // a menu opens while it charges: let go, and don't start again after it
    s.Wait(0.2);
    CHECK(!s.game.Of(Hand::Right).down);
    s.game.place = Place::Playing;
    s.Wait(2), s.Up(kMouse4), s.Wait(1);
    CHECK(s.Cast() == "");
    CHECK(s.TapAndWait(kMouse4) == "Fireball right");
}

static void SavedKeys() {
    Session s;
    s.keys.Set(k2, {kFlames, true}), s.keys.Set(kMouse4, {0, false}), s.keys.Set(0x10, {kFlames, false});
    CHECK(s.keys.All().size() == 1 && s.Label(kFlames) == "  [2 left]");  // not: a form that is gone, a key that can't be used
    s.Down(k2), s.Wait(0.3);
    s.keys.Clear();  // another save is loaded in the middle of it
    s.Wait(1), s.Up(k2);
    CHECK(s.keys.All().empty());
}

// ---------------------------------------------------------------- the window (window.h)

static const std::vector<Key> kThumb = {kMouse4, k2, 0x04, kMouse5, 0x06, 0x07, 0x08, 0x09, k9, k0, kNumPlus, kNumMinus};

static std::string Shown(const std::vector<Tile>& tiles) {  // "0,0 Mouse 4 Flames right*"; * in the hand, ! casting
    std::string all;
    for (const Tile& t : tiles)
        all += (all.empty() ? "" : " | ") + std::to_string(t.row) + "," + std::to_string(t.column) + (t.key ? " " + KeyName(t.key) : "") +
               (t.name.empty() ? "" : " " + t.name) + (t.hand.empty() ? "" : " " + t.hand) +
               (t.look == Tile::InHand ? "*" : t.look == Tile::Casting ? "!" : t.look == Tile::NoSpell ? "-" : "");
    return all;
}
static std::string Playing(Session& s, const Arrangement& spots) { return Shown(TilesToPlay(s.game, s.keys, spots)); }

static void WindowWithoutArranging() {
    Session s;
    const Arrangement none;
    CHECK(Playing(s, none) == "" && DrawPlaying({}, Screen()).parts.empty());  // no spell on any button: no window
    s.PutLeft(k2, kFlames), s.PressInMenu(kMouse4, kFireball), s.PressInMenu(k0, kBlizzard), s.PressInMenu(k9, kShout);
    CHECK(Playing(s, none) == "0,0 2 Flames left | 1,0 9 Unrelenting Force | 2,0 0 Blizzard both | 3,0 Mouse 4 Fireball right");
    s.TapAndWait(k2);
    CHECK(Playing(s, none).find("Flames left*") != std::string::npos);  // it is in that hand now
    s.Tap(kMouse4);
    CHECK(Playing(s, none).find("Fireball right!") != std::string::npos);  // casting
    s.Wait(2);
    CHECK(Playing(s, none).find("Fireball right*") != std::string::npos);
    s.game.Of(Hand::Right).holds = kSword;  // another way of changing hands
    CHECK(Playing(s, none).find("Fireball right") != std::string::npos && Playing(s, none).find("Fireball right*") == std::string::npos);
    s.TapAndWait(k9);
    CHECK(Playing(s, none).find("Unrelenting Force*") != std::string::npos);
    s.game.known.erase(kFireball);
    CHECK(Playing(s, none).find("Fireball right-") != std::string::npos);  // forgotten: grey
    for (Key k : kThumb) s.PressInMenu(k, kHealing);  // more than six: two columns
    CHECK(TilesToPlay(s.game, s.keys, none).size() == 12 && TilesToPlay(s.game, s.keys, none).back().row == 5);
}

static void PressTheButtonsInOrder() {
    Arrangement spots;
    Arranger arranger;
    CHECK(!arranger.On());
    arranger.Start(spots);
    CHECK(arranger.On() && arranger.Marked() == 0 && arranger.Rows(spots) == 4 && spots.Columns() == 3);
    for (Key k : kThumb) CHECK(arranger.OnKey(spots, k));
    for (int i = 0; i < 12; i++) CHECK(spots.At(i) == kThumb[i]);
    CHECK(arranger.Marked() == 11 && arranger.Rows(spots) == 4);  // the grid is full: it doesn't grow by itself
    for (int i = 0; i < 12; i++) arranger.Mark(spots, i), arranger.OnKey(spots, kThumb[11 - i]);  // once more, in another order
    for (int i = 0; i < 12; i++) CHECK(spots.At(i) == kThumb[11 - i]);  // every button exactly once
    CHECK(arranger.OnKey(spots, kPageUp) && spots.Columns() == 4 && spots.At(4) == kThumb[7] && arranger.Rows(spots) == 3);
    for (int i = 0; i < 9; i++) arranger.OnKey(spots, kPageUp);
    CHECK(spots.Columns() == kMostColumns);
    for (int i = 0; i < 9; i++) arranger.OnKey(spots, kPageDown);
    CHECK(spots.Columns() == 1);
    for (Key k : {kHome, kEscape, kTab, kEnter}) {
        arranger.Start(spots);
        CHECK(!arranger.OnKey(spots, k) && !arranger.On());
    }
}

static void MoveSwapAndEmpty() {
    Arrangement spots;
    Arranger arranger;
    arranger.Start(spots);
    arranger.OnKey(spots, kMouse4), arranger.OnKey(spots, k2), arranger.OnKey(spots, k9);
    CHECK(arranger.Marked() == 3);
    CHECK(!arranger.OnKey(spots, kUp) && arranger.Marked() == 0 && !arranger.OnKey(spots, kUp) && arranger.Marked() == 0);
    arranger.OnKey(spots, kRight), arranger.OnKey(spots, kRight), arranger.OnKey(spots, kLeft);
    CHECK(arranger.Marked() == 1);
    CHECK(arranger.OnKey(spots, k9) && spots.At(1) == k9 && spots.At(2) == k2 && spots.At(0) == kMouse4);  // they swap
    arranger.Mark(spots, 0);
    CHECK(arranger.OnKey(spots, k0) && spots.At(0) == k0 && spots.Find(kMouse4) == -1);  // a new one takes the spot over
    arranger.Mark(spots, 7);
    CHECK(arranger.OnKey(spots, k0) && spots.At(7) == k0 && spots.At(0) == 0);  // moved: its old spot is free
    arranger.Mark(spots, 1);
    CHECK(arranger.OnKey(spots, kDelete) && spots.At(1) == 0 && arranger.Marked() == 1 && !arranger.OnKey(spots, kBackspace));
    CHECK(!arranger.OnKey(spots, 0x10) && !arranger.OnKey(spots, kMouse + 1) && !arranger.OnKey(spots, kMouse + 8));  // Q, right button, wheel
    for (int i = 0; i < 50; i++) arranger.OnKey(spots, kDown);
    CHECK(arranger.Marked() < kMostSpots && arranger.Rows(spots) == 12);  // below the grid is room for more
    arranger.OnKey(spots, kNumPlus);
    CHECK(spots.Find(kNumPlus) >= 33);
    arranger.Start(spots);
    CHECK(arranger.Marked() == 0);  // the first free spot
    arranger.OnKey(spots, kPageDown), arranger.OnKey(spots, kPageDown), arranger.OnKey(spots, kPageDown);
    CHECK(spots.Columns() == 3 && spots.Find(kNumPlus) >= 33);  // fewer would not fit on the screen
}

static void WindowLikeTheMouse() {
    Session s;
    Arrangement spots;
    s.PressInMenu(k2, kFlames), s.PressInMenu(k9, kFireball);
    spots.SetColumns(4), spots.Put(k2, 5), spots.Put(kMouse5, 6), spots.Put(k9, 10);
    CHECK(Playing(s, spots) == "0,0 2 Flames right | 0,1 Mouse 5- | 1,1 9 Fireball right");  // no empty rows and columns around it
    s.PressInMenu(k0, kPower), s.PressInMenu(kMouse4, kShout), s.PressInMenu(kNumPlus, kHealing);
    CHECK(Playing(s, spots) == "0,0 2 Flames right | 0,1 Mouse 5- | 1,1 9 Fireball right | 2,0 0 Battle Cry | 2,1 Num + Healing right | "
                               "3,0 Mouse 4 Unrelenting Force");  // no spot yet: under the others
    s.keys.Clear();
    CHECK(Playing(s, spots) == "");
    Arranger arranger;
    arranger.Start(spots);
    CHECK(TilesToArrange(s.game, s.keys, spots, arranger).size() == 12);
}

static void SavedSpots() {
    Arrangement spots;
    CHECK(Arrangement::FromText(spots.ToText()) == spots && Arrangement::FromText("") == spots);
    int spot = 0;
    for (Key k = 1; k < kMouse + 16; k++)  // every button there is, with a gap after every third
        if (CanHoldSpell(k)) {
            CHECK(KeyNamed(KeyName(k)) == k);
            spots.Put(k, spot), spot += spot % 4 == 2 ? 2 : 1;
        }
    spots.SetColumns(4);
    CHECK(Arrangement::FromText(spots.ToText()) == spots);
    std::string windows = spots.ToText();
    for (size_t at = 0; (at = windows.find('\n', at)) != std::string::npos; at += 2) windows.insert(at, "\r");
    CHECK(Arrangement::FromText(windows) == spots);
    // edited by hand, badly
    Arrangement mended = Arrangement::FromText("columns = 99\nspots = 2, 2, nonsense, =, , -, Mouse 4\nwhat = 3");
    CHECK(mended.Columns() == kMostColumns && mended.At(0) == k2 && mended.At(1) == 0 && mended.At(2) == 0);
    CHECK(mended.At(3) == 0x0D && mended.At(5) == 0x0C && mended.At(6) == kMouse4 && mended.Used() == 7);
    CHECK(Arrangement::FromText("columns = 1\nspots = " + std::string(30, ',') + "2").Empty());
    CHECK(Arrangement::FromText("columns = x\nspots").Columns() == kUsualColumns && Arrangement::FromText("spots = " + std::string(999, ',')).Empty());
}

// Everything stays inside its window, the window on the screen and right of the compass, and tiles don't overlap.
static void CheckPicture(const Picture& p, const Screen& screen, bool playing) {
    const double k = p.scale;
    CHECK(k > 0.55 && k <= 1);  // the worst case (34 spells, big screen margins) is still readable
    CHECK(p.x >= screen.left && p.x + p.w * k <= screen.right - 60 && p.y >= screen.top && p.y + p.h * k <= screen.bottom - 89.99);
    if (playing) CHECK(p.x >= screen.right - 430);  // the compass and TrueHUD's boss bars end 440 from the right
    CHECK(p.Has(p.x + 1, p.y + 1) && p.Has(p.x + p.w * k - 1, p.y + p.h * k - 1));
    CHECK(!p.Has(p.x + p.w * k + 1, p.y + 1) && !p.Has(p.x + 1, p.y + p.h * k + 1) && !p.Has(p.x - 1, p.y + 1) && !p.Has(p.x + 1, p.y - 1));
    for (const Part& part : p.parts)
        for (const Shape& s : part) CHECK(s.x >= 0 && s.y >= -0.5 && s.w > 0 && s.h > 0 && s.x + s.w <= p.w + 0.01 && s.y + s.h <= p.h + 0.01);
    for (size_t i = 0; i < p.areas.size(); i++) {
        const Area& a = p.areas[i];
        for (const double at : {0.01, 0.5, 0.99}) CHECK(p.SpotAt(p.x + (a.x + a.w * at) * k, p.y + (a.y + a.h * at) * k) == a.spot);
        CHECK(p.SpotAt(p.x + (a.x - 1) * k, p.y + (a.y + a.h / 2) * k) == -1 && p.SpotAt(p.x + (a.x + a.w / 2) * k, p.y + (a.y + a.h + 1) * k) == -1);
        for (size_t j = 0; j < i; j++) {
            const Area& b = p.areas[j];
            CHECK(a.x >= b.x + b.w || b.x >= a.x + a.w || a.y >= b.y + b.h || b.y >= a.y + a.h);
        }
    }
}

// Every way to have 1 to 34 buttons with a spell in a window: 0 columns = not arranged.
static void PicturesFit() {
    std::vector<Key> all;
    for (Key k = 1; k < kMouse + 16; k++)
        if (CanHoldSpell(k)) all.push_back(k);
    CHECK(all.size() == 34);
    Screen wide;
    wide.left = -213, wide.right = 1493;  // 21:9
    int smaller = 0;
    Session s;
    for (int count = 1; count <= 34; count++) {
        s.PressInMenu(all[count - 1], kFlames);
        for (int columns = 0; columns <= kMostColumns; columns++)
            for (int way = 0; way < (columns ? 6 : 1); way++) {
                Arrangement spots;
                spots.SetColumns(columns ? columns : kUsualColumns);
                const int most = spots.Most();
                int used = 0;
                const auto put = [&](int spot) { if (used < count && spot < most) spots.Put(all[used++], spot); };
                if (columns && way == 0) for (int i = 0; i < most; i++) put(i);          // all of them, from the top
                if (columns && way == 1) for (int i = 0; i < most; i += 2) put(i);       // with gaps
                if (columns && way == 2) for (int i = 0; i < most; i += columns) put(i); // one in each row
                if (columns && way == 3) put(0), put(most - 1);                          // the first and the last spot, the rest without one
                if (columns && way == 4) put(most / 2);
                if (columns && way == 5) for (int i = 0; i < 12; i++) put(i);            // a thumb grid, the rest without a spot
                CHECK(spots.Columns() == (columns ? columns : kUsualColumns));
                const auto tiles = TilesToPlay(s.game, s.keys, spots);
                CHECK(static_cast<int>(tiles.size()) == count);
                for (const Screen& screen : {Screen(), wide}) {
                    for (const double names : {50.0, 83.0, 100.0}) {  // the name of a place, by the player's screen margins
                        Screen now = screen;
                        now.names = names;
                        const Picture playing = DrawPlaying(tiles, now);
                        CheckPicture(playing, now, true);
                        CHECK(playing.y > names && playing.y < names + 10);
                        CHECK(playing.x + playing.w * playing.scale > screen.right - 84.01);  // smaller, but still at the right
                        if (playing.scale < 1) smaller++;
                        if (count <= 12 && way != 3) CHECK(playing.scale == 1);  // never smaller without need
                    }
                    CheckPicture(DrawInMenu(tiles, screen), screen, true);
                    Arranger arranger;
                    arranger.Start(spots);
                    const auto arranging = [&] {
                        return DrawArranging(TilesToArrange(s.game, s.keys, spots, arranger), spots.Columns(), arranger.Marked(),
                                             WithoutSpot(s.keys, spots), screen);
                    };
                    CheckPicture(arranging(), screen, false);
                    for (int i = 0; i < 50; i++) arranger.OnKey(spots, kDown);
                    CheckPicture(arranging(), screen, false);
                    Screen low = screen;
                    low.bottom = 560;  // clicks land on the right spot in a smaller picture too
                    CHECK(columns == 0 || columns > 3 || arranging().h < 500 || DrawArranging(TilesToArrange(s.game, s.keys, spots, arranger), spots.Columns(),
                          arranger.Marked(), WithoutSpot(s.keys, spots), low).scale < 1);
                    CheckPicture(DrawArranging(TilesToArrange(s.game, s.keys, spots, arranger), spots.Columns(), arranger.Marked(),
                                               WithoutSpot(s.keys, spots), low), low, false);
                }
            }
    }
    CHECK(smaller > 0);
    const Picture hint = DrawInMenu({}, Screen());
    CHECK(hint.parts.size() == 1 && hint.Has(hint.x + 1, hint.y + 1) && !hint.Has(hint.x - 1, hint.y) && !Picture().Has(0, 0));
}

// ---------------------------------------------------------------- a picture to look at, without the game

static void Svg(FILE* out, const Picture& p, double dx, double dy) {
    for (const Part& part : p.parts)
        for (const Shape& s : part) {
            const double x = dx + p.x + s.x, y = dy + p.y + s.y;
            if (s.text.empty()) {
                fprintf(out, "<rect x='%g' y='%g' width='%g' height='%g' fill='#%06x' fill-opacity='%g' stroke='#%06x' stroke-opacity='%g'/>\n",
                        x, y, s.w, s.h, s.fill, s.fillAlpha / 100.0, s.line, s.lineAlpha / 100.0);
                continue;
            }
            const char* anchor = s.align == Shape::Left ? "start" : s.align == Shape::Center ? "middle" : "end";
            const double at = s.align == Shape::Left ? x + 2 : s.align == Shape::Center ? x + s.w / 2 : x + s.w - 2;
            fprintf(out, "<text x='%g' y='%g' font-size='%g' fill='#%06x' text-anchor='%s'>%s</text>\n", at, y + 2 + s.size * 0.95, s.size,
                    s.color, anchor, s.text.c_str());
        }
}

static void DrawExample(const char* file) {
    Session s;
    s.PressInMenu(kMouse4, kFlames), s.PutLeft(k2, kHealing), s.PressInMenu(0x04, kFireball), s.PutLeft(kMouse5, kFirebolt);
    s.PressInMenu(0x06, kShout), s.PressInMenu(0x08, kPower), s.PressInMenu(k9, kBlizzard), s.PressInMenu(kNumPlus, kFirebolt);
    Arrangement spots, half;
    for (int i = 0; i < 12; i++) spots.Put(kThumb[i], i);
    for (int i = 0; i < 5; i++) half.Put(kThumb[i], i);
    s.TapAndWait(k2), s.Tap(kMouse4);
    FILE* out = nullptr;
    if (fopen_s(&out, file, "w")) return;
    fprintf(out, "<svg xmlns='http://www.w3.org/2000/svg' width='1000' height='340' viewBox='840 0 1000 340' font-family='Futura Condensed Medium, "
                 "Arial Narrow, sans-serif'>\n<rect x='840' width='1000' height='340' fill='#5b6b78'/>\n");
    Svg(out, DrawPlaying(TilesToPlay(s.game, s.keys, Arrangement()), Screen()), -109, 0);
    Svg(out, DrawPlaying(TilesToPlay(s.game, s.keys, spots), Screen()), 252, 0);
    Arranger arranger;
    arranger.Start(half);
    Svg(out, DrawArranging(TilesToArrange(s.game, s.keys, half, arranger), 3, arranger.Marked(), WithoutSpot(s.keys, half), Screen()), 616, 0);
    fprintf(out, "</svg>\n");
    fclose(out);
}

int main(int count, char** args) {
    BindEveryThumbButton(), RightThenLeftThenOff(), Labels(), ATapCasts(), HoldingHoldsTheSpell(), BothHandsAtOnce();
    SameHandLastPressWins(), TwoHandedSpells(), PowersAndShouts(), HandsDownOrNoMagicka(), SlowToArrive();
    OnlyOurKeysAreTaken(), FavoritesMenu(), RefusesWhatItShould(), ForgottenSpell(), MenusInBetween(), SavedKeys();
    WindowWithoutArranging(), PressTheButtonsInOrder(), MoveSwapAndEmpty(), WindowLikeTheMouse(), SavedSpots(), PicturesFit();
    if (count > 1) DrawExample(args[1]);
    printf("  hotkeys.h and window.h: %d checks, %d failed\n", g_checks, g_failed);
    return g_failed != 0;
}
