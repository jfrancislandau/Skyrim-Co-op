// What Spell Hotkeys does with a key press, with no game code in it: plugin.cpp supplies the game through
// `Game`, and tools/tests/test_spell_hotkeys.cpp supplies a pretend one.
//
// Magic menu or favorites menu: press a key over a spell to put it on that key for the right hand; again = left
// hand; again = off. Powers, shouts and two-handed spells have no side: press = on, again = off. The menu shows
// each spell's keys after its name.
// Playing: a press puts the spell in its hand and casts it. A tap casts it as soon as it is charged; holding the
// key holds the spell, like holding the attack button (Flames keeps burning, a fireball waits for the release).
#pragma once

#include <cstdint>
#include <map>
#include <string>

namespace hotkeys {

using Key = std::uint32_t;     // SKSE key code: keyboard scan code, or 256 + mouse button
using FormId = std::uint32_t;  // 0 = none

constexpr Key kMouse = 256;
constexpr double kShortestFlow = 0.6;   // a tap on a spell that flows (Flames, Healing) lasts this long
constexpr double kShortestShout = 0.1;  // and the shout key is held this long: the first word
constexpr double kOldSpellLeaves = 1.0; // longest wait for the hand's previous spell to end
constexpr double kNewSpellArrives = 0.5; // and for the new one to be in the hand
constexpr double kGiveUp = 3.0;         // nothing started: no magicka, staggered, swimming... (drawing takes 1.5)
constexpr double kLongestCharge = 10.0; // master spells take 3

enum class Place { Elsewhere, Playing, MagicMenu, FavoritesMenu };
enum class Kind { NotMagic, Spell, TwoHandedSpell, Voice };  // Voice = power, lesser power or shout
enum class Hand { Right, Left, Voice };                      // Voice = the shout key
enum class Magic { Idle, Charging, Ready, Flowing };         // what a hand's spell is doing

struct Button {
    Key key;
    bool pressed;  // false on the event that reports the release
    float held;    // seconds; 0 on the first event of a press
};

struct Binding {
    FormId form;
    bool left;  // only means something for one-handed spells
};
inline bool operator==(const Binding& a, const Binding& b) { return a.form == b.form && a.left == b.left; }

class Game {
public:
    virtual ~Game() = default;
    virtual Place Where() = 0;
    virtual std::string ControlOn(Key key) = 0;  // what the game itself uses the key for while playing; "" = nothing
    virtual FormId Highlighted(Place menu) = 0;
    virtual Kind KindOf(FormId form) = 0;
    virtual std::string NameOf(FormId form) = 0;
    virtual bool Knows(FormId form) = 0;
    virtual bool Holds(FormId form, Hand hand) = 0;
    virtual void Equip(FormId form, Hand hand) = 0;
    virtual Magic Casting(Hand hand) = 0;                         // hands only
    virtual void Attack(Hand hand, bool pressed, double held) = 0;  // the hand's attack button, for this frame
    virtual void Say(const std::string& text) = 0;   // on screen
    virtual void Note(const std::string& text) = 0;  // log only
};

// The keys that can hold a spell: what mouse buttons send, and keyboard keys no menu needs.
// Side buttons of MMO mice send the number row and the number pad; plain mice send Mouse 4 and 5.
// Left out: letters and Enter (menus use them), Num * (Community Shaders' on/off key), F1-F12 (Skyrim Together,
// quicksave), the left, right and middle buttons (attack, block, target lock) and the wheel.
inline std::string KeyName(Key key) {
    if (key >= kMouse + 3 && key <= kMouse + 7) return "Mouse " + std::to_string(key - kMouse + 1);
    if (key >= 0x02 && key <= 0x0A) return std::to_string(key - 1);
    if (key >= 0x64 && key <= 0x66) return "F" + std::to_string(key - 0x64 + 13);
    switch (key) {
    case 0x0B: return "0";
    case 0x0C: return "-";
    case 0x0D: return "=";
    case 0x47: return "Num 7";
    case 0x48: return "Num 8";
    case 0x49: return "Num 9";
    case 0x4A: return "Num -";
    case 0x4B: return "Num 4";
    case 0x4C: return "Num 5";
    case 0x4D: return "Num 6";
    case 0x4E: return "Num +";
    case 0x4F: return "Num 1";
    case 0x50: return "Num 2";
    case 0x51: return "Num 3";
    case 0x52: return "Num 0";
    case 0x53: return "Num .";
    case 0xB5: return "Num /";
    }
    return "";
}

inline bool CanHoldSpell(Key key) { return !KeyName(key).empty(); }

// Hotkey1 to Hotkey8: the game's own favorites hotkeys, on 1-8 and Num 1-8.
inline bool IsFavoritesHotkey(const std::string& control) {
    return control.size() == 7 && control.compare(0, 6, "Hotkey") == 0 && control[6] >= '1' && control[6] <= '8';
}

// "Flames  [3 left]" -> "Flames"
inline std::string WithoutLabel(const std::string& text) {
    const size_t at = text.rfind("  [");
    return at != std::string::npos && at > 0 && text.back() == ']' ? text.substr(0, at) : text;
}

class Hotkeys {
public:
    // Returns true when the key is ours and nothing else may react to it.
    bool OnButton(Game& game, const Button& button) {
        if (!CanHoldSpell(button.key)) return false;
        const bool first = button.pressed && button.held == 0.0f;
        const Place place = game.Where();
        if (place == Place::Playing) {
            const auto found = spells_.find(button.key);
            if (!button.pressed) LetGo(button.key);
            if (found == spells_.end()) return false;
            if (first) Use(game, button.key, found->second);
            return true;
        }
        if (first && place != Place::Elsewhere) InMenu(game, button.key, place);
        return false;
    }

    // Once a frame, after the frame's key presses. now = seconds.
    void OnFrame(Game& game, double now) {
        const bool playing = game.Where() == Place::Playing;
        for (int i = 0; i < 3; i++) {
            if (!casts_[i].form) continue;
            if (playing) Continue(game, static_cast<Hand>(i), now);
            else Stop(game, static_cast<Hand>(i));  // a menu opened, or the player died
        }
    }

    // What the menu shows after a spell's name: "  [3 left, Mouse 4 right]", or "" when it is on no key.
    std::string LabelOf(Game& game, FormId form) const {
        std::string keys;
        for (const auto& entry : spells_) {
            if (entry.second.form != form) continue;
            keys += (keys.empty() ? "" : ", ") + KeyName(entry.first);
            if (game.KindOf(form) == Kind::Spell) keys += entry.second.left ? " left" : " right";
        }
        return keys.empty() ? "" : "  [" + keys + "]";
    }

    const std::map<Key, Binding>& All() const { return spells_; }
    bool IsCasting(Key key) const {  // from the press until the spell is over
        for (const Cast& cast : casts_)
            if (cast.form && cast.key == key) return true;
        return false;
    }
    void Set(Key key, Binding spell) {
        if (CanHoldSpell(key) && spell.form) spells_[key] = spell;
    }
    void Clear() {
        spells_.clear();
        for (Cast& cast : casts_) cast = Cast();
    }

private:
    struct Cast {
        FormId form = 0;  // 0 = nothing going on
        Key key = 0;
        bool twoHanded = false;
        bool keyDown = false;
        bool equipped = false;  // the hand was told to take the spell
        bool pressing = false;  // the attack button
        bool begun = false;     // the spell has started
        double since = -1;      // of the current step; -1 = it starts with the next frame
        double held = 0;
        double flowing = -1;    // since when
    };

    std::map<Key, Binding> spells_;
    Cast casts_[3];  // by Hand

    Cast& Of(Hand hand) { return casts_[static_cast<int>(hand)]; }

    void Use(Game& game, Key key, const Binding& spell) {
        const Kind kind = game.KindOf(spell.form);
        if (kind == Kind::NotMagic || !game.Knows(spell.form)) {
            game.Say("You don't know " + game.NameOf(spell.form) + " (" + KeyName(key) + ")");
            return;
        }
        const Hand hand = kind == Kind::Voice ? Hand::Voice : kind == Kind::Spell && spell.left ? Hand::Left : Hand::Right;
        Cast& cast = Of(hand);
        if (cast.form == spell.form) {  // pressed again while it charges or flows: go on with that one
            cast.key = key, cast.keyDown = true;
            return;
        }
        Stop(game, hand);
        if (hand != Hand::Voice) {  // a two-handed spell needs the other hand as well
            const Hand other = hand == Hand::Left ? Hand::Right : Hand::Left;
            if (kind == Kind::TwoHandedSpell || Of(other).twoHanded) Stop(game, other);
        }
        cast.form = spell.form, cast.key = key, cast.keyDown = true, cast.twoHanded = kind == Kind::TwoHandedSpell;
    }

    void LetGo(Key key) {
        for (Cast& cast : casts_)
            if (cast.form && cast.key == key) cast.keyDown = false;
    }

    void Stop(Game& game, Hand hand) {
        Cast& cast = Of(hand);
        if (cast.pressing) game.Attack(hand, false, cast.held);
        cast = Cast();
    }

    // What the cast's spell is doing. The game casts a two-handed spell with either hand, whichever button started it.
    static Magic Doing(Game& game, const Cast& cast, Hand hand) {
        if (hand == Hand::Voice) return Magic::Idle;
        const Magic magic = game.Casting(hand);
        return cast.twoHanded && magic == Magic::Idle ? game.Casting(Hand::Left) : magic;
    }

    void Continue(Game& game, Hand hand, double now) {
        Cast& cast = Of(hand);
        const Magic magic = Doing(game, cast, hand);
        if (cast.since < 0) cast.since = now;
        const double time = now - cast.since;
        if (!cast.equipped) {
            if (magic != Magic::Idle && time < kOldSpellLeaves) return;
            if (!game.Holds(cast.form, hand)) game.Equip(cast.form, hand);
            cast.equipped = true, cast.since = now;
            return;
        }
        if (!cast.pressing) {
            if (!game.Holds(cast.form, hand) && time < kNewSpellArrives) return;
            cast.pressing = true, cast.since = now;
            game.Attack(hand, true, 0);
            return;
        }
        cast.held = time;
        if (magic != Magic::Idle) cast.begun = true;
        if (magic == Magic::Flowing && cast.flowing < 0) cast.flowing = now;
        if (!cast.keyDown && Enough(cast, hand, magic, now)) Stop(game, hand);
        else game.Attack(hand, true, time);
    }

    // The key is up: may the attack button go up too? Too early, and the game cancels the spell.
    static bool Enough(const Cast& cast, Hand hand, Magic magic, double now) {
        if (hand == Hand::Voice) return cast.held >= kShortestShout;
        if (magic == Magic::Ready) return true;
        if (magic == Magic::Flowing) return now - cast.flowing >= kShortestFlow;
        if (magic == Magic::Idle) return cast.begun || cast.held >= kGiveUp;
        return cast.held >= kLongestCharge;
    }

    void InMenu(Game& game, Key key, Place menu) {
        const std::string control = game.ControlOn(key);
        if (menu == Place::FavoritesMenu && IsFavoritesHotkey(control)) {
            // The game sets its own favorites hotkey on this same press. The last choice wins, so step aside.
            if (spells_.erase(key)) game.Say(KeyName(key) + " is a favorites hotkey again");
            return;
        }
        if (!control.empty() && !IsFavoritesHotkey(control)) {
            game.Say(KeyName(key) + " is already " + control + ": change that in Settings > Controls first");
            return;
        }
        const FormId form = game.Highlighted(menu);
        if (!form) return;
        const Kind kind = game.KindOf(form);
        if (kind == Kind::NotMagic || !game.Knows(form)) {
            game.Say("Only spells, powers and shouts can go on " + KeyName(key));
            return;
        }
        const auto found = spells_.find(key);
        const bool here = found != spells_.end() && found->second.form == form;
        if (here && (kind != Kind::Spell || found->second.left)) {
            spells_.erase(found);
            game.Note(KeyName(key) + " is free again");
        } else {
            spells_[key] = {form, here};
            game.Note(game.NameOf(form) + " is now on " + KeyName(key) + (kind != Kind::Spell ? "" : here ? ", left hand" : ", right hand"));
        }
    }
};

}  // namespace hotkeys
