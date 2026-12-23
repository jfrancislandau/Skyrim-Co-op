// What Spell Hotkeys does with a key press, with no game code in it: plugin.cpp supplies the game through
// `Game`, and tools/tests/test_spell_hotkeys.cpp supplies a pretend one.
//
// Magic menu or favorites menu: press a key over a spell, power or shout to put it on that key; press it again
// over the same one to take it off.
// Playing: tap = right hand, tap again = both hands, hold = left hand. Powers and shouts go to the voice slot.
#pragma once

#include <cstdint>
#include <map>
#include <set>
#include <string>

namespace hotkeys {

using Key = std::uint32_t;     // SKSE key code: keyboard scan code, or 256 + mouse button
using FormId = std::uint32_t;  // 0 = none

constexpr Key kMouse = 256;
constexpr float kHoldSeconds = 0.35f;

enum class Place { Elsewhere, Playing, MagicMenu, FavoritesMenu };
enum class Kind { NotMagic, Spell, TwoHandedSpell, Voice };  // Voice = power, lesser power or shout
enum class Slot { Right, Left, Voice };

struct Button {
    Key key;
    bool pressed;  // false on the event that reports the release
    float held;    // seconds; 0 on the first event of a press
};

class Game {
public:
    virtual ~Game() = default;
    virtual Place Where() = 0;
    virtual std::string ControlOn(Key key) = 0;  // what the game itself uses the key for while playing; "" = nothing
    virtual FormId Highlighted(Place menu) = 0;
    virtual Kind KindOf(FormId form) = 0;
    virtual std::string NameOf(FormId form) = 0;
    virtual bool Knows(FormId form) = 0;
    virtual bool InRightHand(FormId form) = 0;
    virtual void Equip(FormId form, Slot slot) = 0;
    virtual void Say(const std::string& text) = 0;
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

class Hotkeys {
public:
    // Returns true when the key is ours and nothing else may react to it.
    bool OnButton(Game& game, const Button& button) {
        if (!CanHoldSpell(button.key)) return false;
        const Place place = game.Where();
        if (place == Place::Playing) return WhilePlaying(game, button);
        waiting_.erase(button.key);  // a menu opened between press and release
        if (button.pressed && button.held == 0.0f && place != Place::Elsewhere) InMenu(game, button.key, place);
        return false;
    }

    const std::map<Key, FormId>& All() const { return spells_; }
    void Set(Key key, FormId form) {
        if (CanHoldSpell(key) && form) spells_[key] = form;
    }
    void Clear() {
        spells_.clear();
        waiting_.clear();
    }

private:
    std::map<Key, FormId> spells_;
    std::set<Key> waiting_;  // pressed while playing, not yet known to be a tap or a hold

    bool WhilePlaying(Game& game, const Button& button) {
        const auto found = spells_.find(button.key);
        if (found == spells_.end()) return false;
        const FormId form = found->second;

        if (button.pressed && button.held == 0.0f) {
            const Kind kind = game.KindOf(form);
            waiting_.erase(button.key);
            if (kind == Kind::NotMagic || !game.Knows(form))
                game.Say("You don't know " + game.NameOf(form) + " (" + KeyName(button.key) + ")");
            else if (kind == Kind::Voice)
                game.Equip(form, Slot::Voice);
            else if (kind == Kind::TwoHandedSpell)
                game.Equip(form, Slot::Right);  // the game fills both hands
            else
                waiting_.insert(button.key);
        } else if (button.held >= kHoldSeconds) {  // still down, or released before a frame saw it held this long
            if (waiting_.erase(button.key)) game.Equip(form, Slot::Left);
        } else if (!button.pressed) {
            if (waiting_.erase(button.key)) game.Equip(form, game.InRightHand(form) ? Slot::Left : Slot::Right);
        }
        return true;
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
        if (game.KindOf(form) == Kind::NotMagic || !game.Knows(form)) {
            game.Say("Only spells, powers and shouts can go on " + KeyName(key));
            return;
        }
        const auto found = spells_.find(key);
        if (found != spells_.end() && found->second == form) {
            spells_.erase(found);
            game.Say(KeyName(key) + " is free again");
        } else {
            spells_[key] = form;
            game.Say(game.NameOf(form) + " is now on " + KeyName(key));
        }
    }
};

}  // namespace hotkeys
