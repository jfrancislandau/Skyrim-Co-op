// Tests for tools/spell-hotkeys/hotkeys.h with a pretend game. Run: python -I tools/spell_hotkeys.py --test
#include "../spell-hotkeys/hotkeys.h"

#include <cstdio>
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
constexpr FormId kFlames = 0x12FCD, kHealing = 0x12FCC, kBlizzard = 0x7E8E4, kPower = 0xCDB70, kShout = 0x13E07, kSword = 0x12EB7;

struct Pretend : Game {
    Place place = Place::Playing;
    FormId highlighted = 0, right = 0, left = 0, voice = 0;
    std::map<Key, std::string> controls{{k1, "Hotkey1"}, {k2, "Hotkey2"}, {0x4F, "Hotkey1"}};
    std::set<FormId> known{kFlames, kHealing, kBlizzard, kPower, kShout};
    std::vector<std::string> said;
    int equips = 0;

    Place Where() override { return place; }
    std::string ControlOn(Key key) override { return controls.count(key) ? controls[key] : ""; }
    FormId Highlighted(Place) override { return highlighted; }
    Kind KindOf(FormId f) override {
        if (f == kFlames || f == kHealing) return Kind::Spell;
        if (f == kBlizzard) return Kind::TwoHandedSpell;
        if (f == kPower || f == kShout) return Kind::Voice;
        return Kind::NotMagic;
    }
    std::string NameOf(FormId f) override { return f == kFlames ? "Flames" : f == kHealing ? "Healing" : "that spell"; }
    bool Knows(FormId f) override { return known.count(f) != 0; }
    bool InRightHand(FormId f) override { return right == f; }
    void Equip(FormId f, Slot slot) override {
        ++equips;
        (slot == Slot::Right ? right : slot == Slot::Left ? left : voice) = f;
    }
    void Say(const std::string& text) override { said.push_back(text); }
    std::string Last() { return said.empty() ? "" : said.back(); }
};

struct Session {
    Pretend game;
    Hotkeys keys;
    bool Down(Key k) { return keys.OnButton(game, {k, true, 0.0f}); }
    bool Held(Key k, float s) { return keys.OnButton(game, {k, true, s}); }
    bool Up(Key k, float s) { return keys.OnButton(game, {k, false, s}); }
    void Tap(Key k) { Down(k), Held(k, 0.05f), Up(k, 0.1f); }
    void Hold(Key k) { Down(k), Held(k, 0.2f), Held(k, 0.4f), Held(k, 0.6f), Up(k, 0.7f); }
    void PressInMenu(Key k, FormId f, Place menu = Place::MagicMenu) {
        game.place = menu, game.highlighted = f;
        Tap(k);
        game.place = Place::Playing;
    }
};

static void BindEveryThumbButton() {
    Session s;
    for (Key k : {kMouse4, k2, Key(0x04), kMouse5, Key(0x06), Key(0x07), Key(0x08), Key(0x09), k9, k0, kNumPlus, kNumMinus}) {
        s.PressInMenu(k, kFlames);
        CHECK(s.keys.All().count(k) == 1);
        CHECK(s.game.Last() == "Flames is now on " + KeyName(k));
    }
    CHECK(s.keys.All().size() == 12);
    CHECK(s.game.equips == 0);  // binding never equips
}

static void TapHoldAndBothHands() {
    Session s;
    s.PressInMenu(kMouse4, kFlames);
    s.PressInMenu(k2, kHealing);
    s.Tap(kMouse4);
    CHECK(s.game.right == kFlames && s.game.left == 0 && s.game.equips == 1);
    s.Hold(k2);
    CHECK(s.game.right == kFlames && s.game.left == kHealing && s.game.equips == 2);  // once, however long it is held
    s.Tap(kMouse4);
    CHECK(s.game.right == kFlames && s.game.left == kFlames);
}

static void HoldOnASlowFrame() {  // pressed and released with no frame in between
    Session s;
    s.PressInMenu(kMouse4, kFlames);
    s.Down(kMouse4), s.Up(kMouse4, 0.5f);
    CHECK(s.game.left == kFlames && s.game.right == 0 && s.game.equips == 1);
}

static void VoiceAndTwoHanded() {
    Session s;
    s.PressInMenu(k9, kShout), s.PressInMenu(k0, kPower), s.PressInMenu(kNumPlus, kBlizzard);
    CHECK(s.Down(k9) && s.game.voice == kShout);  // at once: no tap or hold to tell apart
    CHECK(s.Up(k9, 0.1f) && s.game.equips == 1);
    s.Hold(k0);
    CHECK(s.game.voice == kPower && s.game.equips == 2);
    s.Hold(kNumPlus);
    CHECK(s.game.right == kBlizzard && s.game.left == 0 && s.game.equips == 3);
}

static void OnlyOurKeysAreTaken() {
    Session s;
    CHECK(!s.Down(k2) && !s.Up(k2, 0.1f));  // nothing on it: the game's favorites hotkey works as before
    s.PressInMenu(k2, kFlames);
    CHECK(s.Down(k2) && s.Held(k2, 0.1f) && s.Up(k2, 0.2f));  // every part of the press is ours
    CHECK(!s.Down(k1));
    for (Key k : {Key(0x10), Key(0x1C), Key(0x37), Key(0x3C), Key(0x9C), kMouse, kMouse + 1, kMouse + 2, kMouse + 8, kMouse + 9}) {
        s.PressInMenu(k, kHealing);  // Q, Enter, Num *, F2, Num Enter, left, right, middle, wheel up, wheel down
        CHECK(s.keys.All().size() == 1 && !s.Down(k));
    }
}

static void PressAgainTakesItOff() {
    Session s;
    s.PressInMenu(k2, kFlames), s.PressInMenu(k2, kHealing);
    CHECK(s.keys.All().at(k2) == kHealing);  // another spell replaces it
    s.PressInMenu(k2, kHealing);
    CHECK(s.keys.All().empty() && s.game.Last() == "2 is free again");
    CHECK(!s.Down(k2));
}

static void FavoritesMenu() {
    Session s;
    s.PressInMenu(k2, kFlames);
    s.PressInMenu(k2, kHealing, Place::FavoritesMenu);  // the game puts Healing on its own hotkey 2
    CHECK(s.keys.All().empty() && s.game.Last() == "2 is a favorites hotkey again");
    const size_t said = s.game.said.size();
    s.PressInMenu(k1, kHealing, Place::FavoritesMenu);
    CHECK(s.keys.All().empty() && s.game.said.size() == said);  // never ours: say nothing
    s.PressInMenu(kMouse4, kHealing, Place::FavoritesMenu);
    CHECK(s.keys.All().at(kMouse4) == kHealing);
    s.PressInMenu(k9, kSword, Place::FavoritesMenu);
    CHECK(s.keys.All().count(k9) == 0 && s.game.Last() == "Only spells, powers and shouts can go on 9");
}

static void RefusesWhatItShould() {
    Session s;
    s.game.controls[kMouse4] = "Sprint";
    s.PressInMenu(kMouse4, kFlames);
    CHECK(s.keys.All().empty() && s.game.Last() == "Mouse 4 is already Sprint: change that in Settings > Controls first");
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
    s.Tap(k9);
    CHECK(s.game.equips == 0 && s.game.Last() == "You don't know Flames (9)");
}

static void MenusBetweenPressAndRelease() {
    Session s;
    s.PressInMenu(kMouse4, kFlames);
    s.game.place = Place::Elsewhere;
    CHECK(!s.Down(kMouse4) && !s.Up(kMouse4, 0.1f));  // dialogue, console, search box: not ours
    s.Down(kMouse4);
    s.game.place = Place::Playing;
    s.Held(kMouse4, 0.5f), s.Up(kMouse4, 0.6f);  // pressed in a menu, released in the game
    CHECK(s.game.equips == 0);
    s.Down(kMouse4);
    s.game.place = Place::Elsewhere;
    s.Held(kMouse4, 0.2f);
    s.game.place = Place::Playing;
    s.Up(kMouse4, 0.3f);
    CHECK(s.game.equips == 0);
}

static void TwoKeysAtOnce() {
    Session s;
    s.PressInMenu(kMouse4, kFlames), s.PressInMenu(k9, kHealing);
    s.Down(kMouse4), s.Down(k9), s.Up(k9, 0.1f), s.Held(kMouse4, 0.4f), s.Up(kMouse4, 0.5f);
    CHECK(s.game.right == kHealing && s.game.left == kFlames && s.game.equips == 2);
}

static void SavedKeys() {
    Hotkeys keys;
    keys.Set(k2, kFlames), keys.Set(kMouse4, 0), keys.Set(0x10, kFlames);  // a form that is gone, a key that can't be used
    CHECK(keys.All().size() == 1);
    keys.Clear();
    CHECK(keys.All().empty());
}

int main() {
    BindEveryThumbButton(), TapHoldAndBothHands(), HoldOnASlowFrame(), VoiceAndTwoHanded(), OnlyOurKeysAreTaken();
    PressAgainTakesItOff(), FavoritesMenu(), RefusesWhatItShould(), ForgottenSpell(), MenusBetweenPressAndRelease();
    TwoKeysAtOnce(), SavedKeys();
    printf("  hotkeys.h: %d checks, %d failed\n", g_checks, g_failed);
    return g_failed != 0;
}
