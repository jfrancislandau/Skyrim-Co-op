// Spell Hotkeys: an SKSE plugin for Skyrim SE 1.6.1170. hotkeys.h decides what a key press does; this file
// connects it to the game. Built by tools/spell_hotkeys.py against the SKSE source in MO2/downloads.
//
// Co-op: spells go through the game's own equip functions, the ones Skyrim Together watches to tell the other
// player what you hold. It reads the hand slot without checking it, so never pass an empty slot.
// Casting is a press of the game's own attack control, made here: charging, magicka, animations, perks and what
// the other player sees are the game's work, exactly as if you had pressed the attack button.
// The window (window.h) is drawn into the game's own HUD, with the drawing calls every Flash movie has: no extra
// menu that could take the mouse, no graphics hook, and nothing the other player gets.
//
// Two threads. The game reads the keys on one of its worker threads, so Listener::ReceiveEvent runs there: keys,
// casting, arranging, saving, and working out what the menus should show. Menus are Flash movies, which only stand one
// thread at a time: everything that touches one is in the part "the menus", and runs only in SKSE's UI tasks, where the
// game works on its menus. (Reading the HUD from the key thread crashed the game on 2026-12-23.) See "between the two
// threads" for what they tell each other.
#include "skse64/GameAPI.h"
#include "skse64/GameData.h"
#include "skse64/GameForms.h"
#include "skse64/GameInput.h"
#include "skse64/GameMenus.h"
#include "skse64/GameObjects.h"
#include "skse64/GameReferences.h"
#include "skse64/Hooks_UI.h"
#include "skse64/PluginAPI.h"
#include "skse64/ScaleformMovie.h"
#include "skse64/ScaleformValue.h"
#include "skse64_common/skse_version.h"

#include <ShlObj.h>
#include <atomic>
#include <cstdarg>
#include <cstddef>
#include <initializer_list>
#include <memory>
#include <mutex>
#include <set>

#include "hotkeys.h"
#include "window.h"

using namespace hotkeys;

namespace {

// ---------------------------------------------------------------- game functions SKSE's source has no name for
// spell_hotkeys.py reads the "// id" comments and stops if the Address Library disagrees with an address.

typedef void (*EquipSpell_t)(EquipManager*, Actor*, SpellItem*, BGSEquipSlot*);
typedef void (*EquipShout_t)(EquipManager*, Actor*, TESShout*);
typedef bool (*HasSpell_t)(Actor*, SpellItem*);
typedef void (*Notify_t)(const char* text, const char* sound, bool skipIfQueued);
RelocAddr<EquipSpell_t> g_equipSpell(0x006C9A00);  // id 38895
RelocAddr<EquipShout_t> g_equipShout(0x006C9AE0);  // id 38897
RelocAddr<HasSpell_t> g_hasSpell(0x006C4C50);      // id 38782
RelocAddr<Notify_t> g_notify(0x0097A5E0);          // id 52933

constexpr UInt32 kFormBothHands = 0x00013F45;  // Skyrim.esm equip slot of the two-handed (master) spells
constexpr UInt32 kFavoritesControls = 0x908;   // the control groups the game's own Hotkey1-8 need switched on

// From CommonLibSSE: the player's casters by hand, and in a caster what its spell is doing.
static_assert(offsetof(Actor, unk1A0) == 0x1A8 && offsetof(Actor, unk1A8) == 0x1B0, "left and right caster");
static_assert(offsetof(Actor, equippedShout) == 0x1E8, "shout or power");
constexpr size_t kCasterState = 0x30;  // seen in the game: 0 idle, 1, 2, 4, 5 charging or letting go, 3 ready, 6 flowing

static_assert(offsetof(InputManager, unk108) == 0x108, "control context stack");
static_assert(offsetof(InputManager, unk120) == 0x120, "enabled control groups");
static_assert(offsetof(InputManager, allowTextInput) == 0x128, "text entry counter");

// ---------------------------------------------------------------- log (Documents\My Games\...\SKSE\SpellHotkeys.log)

FILE* g_log = nullptr;
std::wstring g_folder;  // where SKSE and its plugins keep their logs; "" = unknown

void OpenLog() {
    PWSTR documents = nullptr;
    if (SUCCEEDED(SHGetKnownFolderPath(FOLDERID_Documents, 0, nullptr, &documents))) {
        g_folder = std::wstring(documents) + L"\\My Games\\Skyrim Special Edition\\SKSE\\";
        g_log = _wfsopen((g_folder + L"SpellHotkeys.log").c_str(), L"w", _SH_DENYWR);
    }
    CoTaskMemFree(documents);
}

void Log(const char* format, ...) {
    if (!g_log) return;
    _lock_file(g_log);  // both threads write here
    va_list args;
    va_start(args, format);
    vfprintf(g_log, format, args);
    va_end(args);
    fputc('\n', g_log);
    fflush(g_log);
    _unlock_file(g_log);
}

// Says once for each thread what the game uses it for.
class ThreadNote {
public:
    explicit ThreadNote(const char* what) : what_(what) {}
    void Here() {
        const DWORD id = GetCurrentThreadId();
        std::lock_guard<std::mutex> lock(mutex_);
        if (known_.size() < 40 && known_.insert(id).second) Log("thread %lu %s", id, what_);
    }

private:
    const char* what_;
    std::mutex mutex_;
    std::set<DWORD> known_;
};

// ---------------------------------------------------------------- between the two threads

struct Wish {  // from the key thread: what the menus should show
    bool draw = false;  // false = nothing new
    Place place = Place::Elsewhere;
    std::map<FormId, std::string> labels;  // in a menu: what stands after a spell's name in its list
    std::vector<Tile> tiles;               // the window
    bool arranging = false;
    int columns = 1, marked = 0;
    std::vector<Key> rest;  // buttons without a spot
};
struct Seen {  // from the menus, everything of one moment
    unsigned number = 0;
    bool loading = true;            // a loading screen, or nobody has looked yet
    Place menu = Place::Elsewhere;  // the magic or the favorites menu, when it is open with nothing over it
    FormId highlighted = 0;         // in that menu
    double mouseX = 0, mouseY = 0;  // in the magic menu
    std::shared_ptr<const Picture> window;  // as it is in the magic menu now, for clicks; none = not there
};

// Held only to copy these, never while calling the game or SKSE: a menu may run code that waits for the key thread.
std::mutex g_between;
Wish g_wish;
Seen g_seen;
bool g_uiTaskWaits = false;  // never more than one

// ---------------------------------------------------------------- the game, as hotkeys.h sees it. On the key thread

// The game's own attack controls, pressed for the player. The events live here; the game reads them this frame.
struct Presses {
    alignas(8) char events[3][sizeof(ButtonEvent)] = {};
    alignas(8) char real[sizeof(ButtonEvent)] = {};  // a copy of a real press: its class and everything not set below
    bool sent[3] = {};
    const char* controls[3] = {};  // the game's own copies of their names, by Hand. Filled when the game is ready:
                                   // a BSFixedString here would call the game while the DLL is being loaded.

    ButtonEvent* At(int i) { return reinterpret_cast<ButtonEvent*>(events[i]); }

    void Add(int hand, bool pressed, double held) {
        ButtonEvent* event = At(hand);
        memcpy(events[hand], real, sizeof(real));
        *reinterpret_cast<const char**>(events[hand] + 0x18) = controls[hand];
        event->keyMask = 0xFF;  // no key
        // the key the player has the control on, for mods that look at that
        const auto* context = InputManager::GetSingleton()->context[InputManager::kContext_Gameplay];
        for (int mouse = 1; context && mouse >= 0 && event->keyMask == 0xFF; mouse--) {
            const auto& map = mouse ? context->mouseMap : context->keyboardMap;
            for (UInt32 i = 0; i < map.count; i++) {
                if (map.entries[i].name.data != controls[hand] || map.entries[i].buttonID >= 0xFF) continue;
                event->keyMask = map.entries[i].buttonID;
                event->deviceType = mouse ? kDeviceType_Mouse : kDeviceType_Keyboard;
                break;
            }
        }
        const float value = pressed ? 1.0f : 0.0f;
        memcpy(&event->flags, &value, sizeof(value));
        event->timer = static_cast<float>(held);
        sent[hand] = true;
    }
    void Send(InputEvent** first) {
        for (int i = 0; i < 3; i++) {
            if (!sent[i]) continue;
            At(i)->next = *first;
            *first = At(i);
            sent[i] = false;
        }
    }
};
static_assert(offsetof(ButtonEvent, controlID) == 0x18 && offsetof(ButtonEvent, flags) == 0x28, "ButtonEvent");
Presses g_presses;

class Skyrim : public Game {
public:
    // Once a frame, before anything else.
    void Look() {
        const ULONGLONG now = GetTickCount64();
        std::lock_guard<std::mutex> lock(g_between);
        if (g_seen.number == seen_.number) {
            late_++;
        } else {
            late_ = 0, looked_ = now;
            seen_ = g_seen;
        }
        gone_ = late_ > 5 && now - looked_ > 100;  // both: a slow frame is no reason, nor are a few quick ones
    }
    const Seen& Menus() const { return seen_; }
    // The player and what they know may be half loaded behind a loading screen. Only a look of just now says there is none.
    bool Loading() const { return seen_.loading || late_ > 0; }

    Place Where() override {
        const InputManager* input = InputManager::GetSingleton();
        if (!input || !*g_thePlayer) return Place::Elsewhere;
        if (input->allowTextInput != 0) return Place::Elsewhere;  // typing in a search box
        const auto& contexts = reinterpret_cast<const tArray<UInt32>&>(input->unk108);
        if (!contexts.entries || contexts.count == 0) return Place::Elsewhere;
        // The last context is the active one. With Skyrim Souls the game keeps running behind an open menu, so
        // "not paused" would not mean "playing".
        if (contexts.entries[contexts.count - 1] == InputManager::kContext_Gameplay) {
            const bool enabled = (input->unk120 & kFavoritesControls) == kFavoritesControls;  // off in beast form
            return enabled && !(*g_thePlayer)->IsDead(1) ? Place::Playing : Place::Elsewhere;
        }
        return gone_ ? Place::Elsewhere : seen_.menu;
    }

    std::string ControlOn(Key key) override {
        const bool mouse = key >= kMouse;
        const auto* context = InputManager::GetSingleton()->context[InputManager::kContext_Gameplay];
        if (!context) return "";
        const auto& map = mouse ? context->mouseMap : context->keyboardMap;
        for (UInt32 i = 0; i < map.count; i++)
            if (map.entries[i].buttonID == (mouse ? key - kMouse : key) && map.entries[i].name.data)
                return map.entries[i].name.data;
        return "";
    }

    // What was highlighted a frame or two ago: before the menu itself could do something with this key.
    FormId Highlighted(Place menu) override { return menu == seen_.menu ? seen_.highlighted : 0; }

    Kind KindOf(FormId id) override {
        TESForm* form = LookupFormByID(id);
        if (!form) return Kind::NotMagic;
        if (form->formType == kFormType_Shout) return Kind::Voice;
        if (form->formType != kFormType_Spell) return Kind::NotMagic;
        const auto* spell = static_cast<SpellItem*>(form);
        if (!spell->equipType.equipSlot) return Kind::NotMagic;
        switch (spell->data.type) {
        case SpellItem::kTypeSpell:
            return spell->equipType.equipSlot->formID == kFormBothHands ? Kind::TwoHandedSpell : Kind::Spell;
        case SpellItem::kTypePower:
        case SpellItem::kTypeLesserPower:
            return Kind::Voice;
        }
        return Kind::NotMagic;
    }

    std::string NameOf(FormId id) override {
        TESForm* form = LookupFormByID(id);
        const char* name = nullptr;
        if (form && form->formType == kFormType_Shout) name = static_cast<TESShout*>(form)->fullName.name.data;
        if (form && form->formType == kFormType_Spell) name = static_cast<SpellItem*>(form)->fullName.name.data;
        return name && *name ? name : "that spell";
    }

    bool Knows(FormId id) override {
        TESForm* form = LookupFormByID(id);
        if (!form) return false;
        if (form->formType == kFormType_Shout) return true;  // shouts are never unlearned
        return form->formType == kFormType_Spell && g_hasSpell(*g_thePlayer, static_cast<SpellItem*>(form));
    }

    bool Holds(FormId id, Hand hand) override {
        const PlayerCharacter* player = *g_thePlayer;
        if (hand == Hand::Voice) return player->equippedShout && player->equippedShout->formID == id;
        const ActorProcessManager* process = player->processManager;
        const TESForm* held = process ? process->equippedObject[hand == Hand::Left ? ActorProcessManager::kEquippedHand_Left
                                                                                   : ActorProcessManager::kEquippedHand_Right]
                                      : nullptr;
        return held && held->formID == id;
    }

    void Equip(FormId id, Hand hand) override {
        TESForm* form = LookupFormByID(id);
        EquipManager* manager = EquipManager::GetSingleton();
        if (!form || !manager) return;
        if (form->formType == kFormType_Shout) {
            g_equipShout(manager, *g_thePlayer, static_cast<TESShout*>(form));
            return;
        }
        auto* spell = static_cast<SpellItem*>(form);
        BGSEquipSlot* where = hand == Hand::Right  ? GetRightHandSlot()  // a two-handed spell fills both by itself
                              : hand == Hand::Left ? GetLeftHandSlot()
                                                   : spell->equipType.equipSlot;
        if (where) g_equipSpell(manager, *g_thePlayer, spell, where);
    }

    Magic Casting(Hand hand) override {
        const auto* caster = static_cast<const char*>(hand == Hand::Left ? (*g_thePlayer)->unk1A0 : (*g_thePlayer)->unk1A8);
        const UInt32 state = caster ? *reinterpret_cast<const UInt32*>(caster + kCasterState) : 0;
        return state == 0 ? Magic::Idle : state == 3 ? Magic::Ready : state >= 6 ? Magic::Flowing : Magic::Charging;
    }

    void Attack(Hand hand, bool pressed, double held) override { g_presses.Add(static_cast<int>(hand), pressed, held); }

    void Say(const std::string& text) override {
        Log("%s", text.c_str());
        g_notify(text.c_str(), nullptr, true);
    }
    void Note(const std::string& text) override { Log("%s", text.c_str()); }

private:
    Seen seen_;
    int late_ = 0;  // frames since the last look at the menus came in
    ULONGLONG looked_ = 0;
    bool gone_ = false;  // nobody looks at the menus any more, so what was seen last doesn't count
};

Skyrim g_game;
Hotkeys g_hotkeys;
std::mutex g_mutex;  // for these two: the game may write a save from another thread. No UI task takes it

// ---------------------------------------------------------------- where each button sits
// In a file of the player's own, not in the save: the mouse stays the same whichever character is loaded, and
// neither a new game nor an update of the mod can lose it.

Arrangement g_spots;
Arranger g_arranger;

void LoadSpots() {
    FILE* file = g_folder.empty() ? nullptr : _wfsopen((g_folder + L"SpellHotkeys.ini").c_str(), L"rb", _SH_DENYNO);
    if (!file) return;
    char text[4096];
    const size_t size = fread(text, 1, sizeof(text), file);
    fclose(file);
    g_spots = Arrangement::FromText(std::string(text, size));
    Log("%d spots, %d columns", g_spots.Used(), g_spots.Columns());
}

void SaveSpots() {
    if (g_folder.empty()) return;
    const std::wstring path = g_folder + L"SpellHotkeys.ini", fresh = path + L".new";
    const std::string text = g_spots.ToText();
    FILE* file = _wfsopen(fresh.c_str(), L"wb", _SH_DENYRW);
    bool written = file && fwrite(text.data(), 1, text.size(), file) == text.size();
    if (file && fclose(file) != 0) written = false;
    if (!written || !MoveFileExW(fresh.c_str(), path.c_str(), MOVEFILE_REPLACE_EXISTING))
        Log("ERROR: could not write SpellHotkeys.ini (%lu)", GetLastError());
}

// ---------------------------------------------------------------- the menus. Only in SKSE's UI tasks, down to "asking for a look"

bool IsOpen(const char* menu) {
    BSFixedString name(menu);
    const bool open = MenuManager::GetSingleton()->IsMenuOpen(&name);
    name.Release();
    return open;
}

GFxMovieView* ViewOf(const char* menu) {  // good for this task only: the game may throw the menu away after it
    BSFixedString name(menu);
    GFxMovieView* view = MenuManager::GetSingleton()->GetMovieView(&name);
    name.Release();
    return view;
}

FormId HighlightedIn(Place menu) {
    const bool magic = menu == Place::MagicMenu;
    GFxMovieView* view = ViewOf(magic ? "MagicMenu" : "FavoritesMenu");
    if (!view) return 0;
    // SkyUI's lists; SKSE adds formId to every entry
    GFxValue value;
    const bool found = view->GetVariable(
        &value, magic ? "_root.Menu_mc.inventoryLists.itemList.selectedEntry.formId"
                      : "_root.MenuHolder.Menu_mc.itemList.selectedEntry.formId");
    if (!found || value.GetType() != GFxValue::kType_Number) return 0;
    return static_cast<FormId>(static_cast<UInt64>(value.GetNumber()));
}

// The keys, after each spell's name in the menu. The game fills the list anew whenever something in it changes, so this
// looks again ten times a second.
void ShowKeys(Place menu, const std::map<FormId, std::string>& labels) {
    static ULONGLONG next = 0;
    static std::map<FormId, std::string> last;
    if (labels == last && GetTickCount64() < next) return;
    next = GetTickCount64() + 100, last = labels;
    const bool magic = menu == Place::MagicMenu;
    GFxMovieView* view = ViewOf(magic ? "MagicMenu" : "FavoritesMenu");
    if (!view) return;
    const std::string list = magic ? "_root.Menu_mc.inventoryLists.itemList" : "_root.MenuHolder.Menu_mc.itemList";
    GFxValue entries;
    if (!view->GetVariable(&entries, (list + "._entryList").c_str()) || entries.GetType() != GFxValue::kType_Array) return;
    bool changed = false;
    for (UInt32 i = 0, count = entries.GetArraySize(); i < count; i++) {
        GFxValue entry, form, text;
        if (!entries.GetElement(i, &entry) || !entry.IsObject()) continue;
        if (!entry.GetMember("formId", &form) || form.GetType() != GFxValue::kType_Number) continue;
        if (!entry.GetMember("text", &text) || text.GetType() != GFxValue::kType_String || !text.GetString()) continue;
        const std::string shown = text.GetString();
        const auto label = labels.find(static_cast<FormId>(static_cast<UInt64>(form.GetNumber())));
        const std::string wanted = WithoutLabel(shown) + (label == labels.end() ? "" : label->second);
        if (wanted == shown) continue;
        GFxValue fresh;
        fresh.SetString(wanted.c_str());  // the menu makes its own copy
        entry.SetMember("text", &fresh);
        changed = true;
    }
    if (changed) view->Invoke((list + ".UpdateList").c_str(), nullptr, static_cast<GFxValue*>(nullptr), 0);
    // The card beside the list copies the name from it, once, and would go on showing keys that have changed since.
    const char* card = "_root.Menu_mc.itemCard.ItemName.text";
    GFxValue title;
    if (!magic || !view->GetVariable(&title, card) || title.GetType() != GFxValue::kType_String || !title.GetString()) return;
    const std::string before = title.GetString(), clean = WithoutLabel(before);
    if (clean == before) return;
    GFxValue fresh;
    fresh.SetString(clean.c_str());
    view->SetVariable(card, &fresh, 1);
}

// Draws a picture into one of the game's menus, and afterwards only the parts of it that changed.
class Board {
public:
    Board(const char* menu, const char* parent, bool hud) : menu_(menu), parent_(parent), hud_(hud) {}

    void Show(const Picture& picture) {
        GFxMovieView* view = ViewOf(menu_);
        // The game makes a menu anew whenever it opens, and the HUD after some loads.
        double x = 0;
        if (!view || !Number(view, clip_ + "._x", x)) {
            shown_ = Picture(), window_ = nullptr, visible_ = false;
            if (!view || picture.parts.empty() || !Create(view)) return;
        }
        if (picture.parts.empty()) return SetVisible(view, false);
        if (shown_.parts.empty() || picture.x != shown_.x || picture.y != shown_.y || picture.scale != shown_.scale) {
            Set(view, clip_ + "._x", picture.x), Set(view, clip_ + "._y", picture.y);
            Set(view, clip_ + "._xscale", picture.scale * 100), Set(view, clip_ + "._yscale", picture.scale * 100);
        }
        for (size_t i = 0; i < picture.parts.size(); i++)
            if (i >= shown_.parts.size() || !(picture.parts[i] == shown_.parts[i])) Draw(view, i, picture.parts[i]);
        for (size_t i = picture.parts.size(); i < shown_.parts.size(); i++) Call(view, PartName(i) + ".removeMovieClip", {});
        shown_ = picture, window_ = std::make_shared<Picture>(picture);
        SetVisible(view, true);
    }
    void Hide() {
        if (visible_) Show(Picture());
    }
    std::shared_ptr<const Picture> Shown() const { return window_; }

    // SkyUI's menus ask Flash for the visible area in the same way. Without an answer it is a 16:9 screen.
    Screen Frame() {
        Screen screen;
        GFxMovieView* view = ViewOf(menu_);
        if (!view) return screen;
        double x, y, w, h;
        const std::string visible = "_global.Stage.visibleRect.";
        const bool known = Number(view, visible + "x", x) && Number(view, visible + "y", y) && Number(view, visible + "width", w) &&
                           Number(view, visible + "height", h) && w >= 640 && h >= 360;
        if (known) screen.left = x, screen.top = y, screen.right = x + w, screen.bottom = y + h;
        // the text with the place's name ends 35 below its clip, which the game moves by the player's screen margins
        const bool named = hud_ && Number(view, parent_ + "._y", y) && Number(view, parent_ + ".LocationLockBase._y", h);
        if (named) screen.names = y + h + 35;
        char line[200];
        sprintf_s(line, "%s: visible area %g, %g to %g, %g (%s)", menu_, screen.left, screen.top, screen.right, screen.bottom,
                  known ? "from Flash" : "DEFAULT, no answer from Flash");
        std::string all = line;
        if (hud_) {
            sprintf_s(line, ", place names end at %g (%s)", screen.names, named ? "from Flash" : "DEFAULT, no answer from Flash");
            all += line;
        }
        if (all != logged_) Log("%s", all.c_str());
        logged_ = all;
        return screen;
    }
    bool Cursor(double& x, double& y) const {
        GFxMovieView* view = ViewOf(menu_);
        return view && Number(view, "_root._xmouse", x) && Number(view, "_root._ymouse", y);
    }

private:
    const char* menu_;
    const std::string parent_, name_ = "CoopSpellButtons", holder_ = parent_ + "." + name_, clip_ = holder_ + ".window";
    const bool hud_;
    Picture shown_;
    std::shared_ptr<const Picture> window_;  // the same, for the key thread
    bool visible_ = false;
    std::string logged_;  // what the log says about the visible area

    std::string PartName(size_t i) const { return clip_ + ".part" + std::to_string(i); }

    static bool Number(GFxMovieView* view, const std::string& path, double& number) {
        GFxValue value;
        if (!view->GetVariable(&value, path.c_str()) || value.GetType() != GFxValue::kType_Number) return false;
        number = value.GetNumber();
        return true;
    }
    static void Set(GFxMovieView* view, const std::string& path, double number) {
        GFxValue value;
        value.SetNumber(number);
        view->SetVariable(path.c_str(), &value, 1);
    }
    static void Set(GFxMovieView* view, const std::string& path, bool yes) {
        GFxValue value;
        value.SetBool(yes);
        view->SetVariable(path.c_str(), &value, 1);
    }
    static void Set(GFxMovieView* view, const std::string& path, const char* text) {
        GFxValue value;
        value.SetString(text);
        view->SetVariable(path.c_str(), &value, 1);
    }
    static void Call(GFxMovieView* view, const std::string& path, std::initializer_list<double> numbers) {
        GFxValue args[4];
        UInt32 count = 0;
        for (const double number : numbers) args[count++].SetNumber(number);
        view->Invoke(path.c_str(), nullptr, args, count);
    }
    static void NewClip(GFxMovieView* view, const std::string& parent, const std::string& name, double depth) {
        GFxValue args[2];
        args[0].SetString(name.c_str()), args[1].SetNumber(depth);
        view->Invoke((parent + ".createEmptyMovieClip").c_str(), nullptr, args, 2);
    }

    // The HUD keeps a list of what it is made of, and each thing in it says in which modes it shows. SkyUI's widgets
    // are in that list with these modes; so is the window, and the game hides it in menus, in a cart and so on.
    bool Create(GFxMovieView* view) {
        // The picture's place counts from the corner of the stage, but the HUD's own clip stands in the middle of it.
        double x = 0, y = 0;
        if (hud_ && (!Number(view, parent_ + "._x", x) || !Number(view, parent_ + "._y", y))) return false;
        GFxValue depth;
        view->Invoke((parent_ + ".getNextHighestDepth").c_str(), &depth, static_cast<GFxValue*>(nullptr), 0);
        if (depth.GetType() != GFxValue::kType_Number) return false;  // the menu is not ready yet
        NewClip(view, parent_, name_, depth.GetNumber()), NewClip(view, holder_, "window", 1);
        double made = 0;
        if (!Number(view, clip_ + "._x", made)) return false;
        if (hud_) {
            Set(view, holder_ + "._x", -x), Set(view, holder_ + "._y", -y);
            for (const char* mode : {"All", "StealthMode", "Favor", "Swimming", "HorseMode", "WarHorseMode"})
                Set(view, holder_ + "." + mode, true);
            GFxValue holder, now;
            view->GetVariable(&holder, holder_.c_str());
            view->Invoke((parent_ + ".HudElements.push").c_str(), nullptr, &holder, 1);
            view->Invoke((parent_ + ".CheckAgainstHudMode").c_str(), &now, &holder, 1);
            if (now.GetType() == GFxValue::kType_Bool) Set(view, holder_ + "._visible", now.GetBool());
        }
        Log("window ready in %s", menu_);
        visible_ = true;
        return true;
    }
    void SetVisible(GFxMovieView* view, bool visible) {
        if (visible != visible_) Set(view, clip_ + "._visible", visible);
        visible_ = visible;
    }

    void Draw(GFxMovieView* view, size_t index, const Part& part) {
        const std::string clip = PartName(index);
        NewClip(view, clip_, "part" + std::to_string(index), static_cast<double>(index + 1));  // takes the old one's place
        for (size_t i = 0; i < part.size(); i++) {
            const Shape& s = part[i];
            if (s.text.empty()) {
                Call(view, clip + ".lineStyle", {1, static_cast<double>(s.line), static_cast<double>(s.lineAlpha)});
                Call(view, clip + ".beginFill", {static_cast<double>(s.fill), static_cast<double>(s.fillAlpha)});
                Call(view, clip + ".moveTo", {s.x, s.y});
                Call(view, clip + ".lineTo", {s.x + s.w, s.y});
                Call(view, clip + ".lineTo", {s.x + s.w, s.y + s.h});
                Call(view, clip + ".lineTo", {s.x, s.y + s.h});
                Call(view, clip + ".lineTo", {s.x, s.y});
                Call(view, clip + ".endFill", {});
                continue;
            }
            const std::string name = "text" + std::to_string(i), field = clip + "." + name;
            GFxValue args[6];
            args[0].SetString(name.c_str());
            const double numbers[] = {static_cast<double>(i + 1), s.x, s.y, s.w, s.h};
            for (int n = 0; n < 5; n++) args[n + 1].SetNumber(numbers[n]);
            view->Invoke((clip + ".createTextField").c_str(), nullptr, args, 6);
            Set(view, field + ".selectable", false);
            Set(view, field + ".html", true);
            Set(view, field + ".multiline", s.wrap);
            Set(view, field + ".wordWrap", s.wrap);
            Set(view, field + ".textAutoSize", "shrink");  // a long name gets smaller letters
            Set(view, field + ".htmlText", Html(s).c_str());
        }
    }
    static std::string Html(const Shape& s) {
        char font[160];
        sprintf_s(font, "<p align='%s'><font face='$EverywhereMediumFont' size='%d' color='#%06X'>",
                  s.align == Shape::Left ? "left" : s.align == Shape::Center ? "center" : "right", static_cast<int>(s.size), s.color);
        std::string text = font;
        for (const char c : s.text) {
            if (c == '<') text += "&lt;";
            else if (c == '>') text += "&gt;";
            else if (c == '&') text += "&amp;";
            else text += c;
        }
        return text + "</font></p>";
    }
};

Board g_hud("HUD Menu", "_root.HUDMovieBaseInstance", true), g_magicMenu("MagicMenu", "_root", false);

void Show(const Wish& wish) {
    if (wish.place == Place::MagicMenu || wish.place == Place::FavoritesMenu) ShowKeys(wish.place, wish.labels);
    if (wish.place == Place::MagicMenu) {
        const Screen screen = g_magicMenu.Frame();
        g_magicMenu.Show(wish.arranging ? DrawArranging(wish.tiles, wish.columns, wish.marked, wish.rest, screen)
                                        : DrawInMenu(wish.tiles, screen));
    }
    if (wish.place == Place::Playing) g_hud.Show(DrawPlaying(wish.tiles, g_hud.Frame()));
    else g_hud.Hide();  // whatever the HUD itself does: the buttons don't work now
}

std::atomic<bool> g_drawing{false};

class UiTask : public UIDelegate_v1 {
public:
    void Run() override {
        note_.Here();
        g_drawing = true;
        Wish wish;
        {
            std::lock_guard<std::mutex> lock(g_between);
            std::swap(wish, g_wish);
            g_uiTaskWaits = false;
        }
        Seen seen;
        seen.number = ++number_;
        seen.loading = IsOpen("Loading Menu");
        if (!seen.loading) {
            if (wish.draw) Show(wish);
            if (!IsOpen("Console") && !IsOpen("MessageBoxMenu"))
                seen.menu = IsOpen("MagicMenu") ? Place::MagicMenu : IsOpen("FavoritesMenu") ? Place::FavoritesMenu : Place::Elsewhere;
            if (seen.menu != Place::Elsewhere) seen.highlighted = HighlightedIn(seen.menu);
            if (seen.menu == Place::MagicMenu && g_magicMenu.Cursor(seen.mouseX, seen.mouseY)) seen.window = g_magicMenu.Shown();
        }
        {
            std::lock_guard<std::mutex> lock(g_between);
            std::swap(seen, g_seen);
        }
        g_drawing = false;
    }
    void Dispose() override {}  // there is one, for good

private:
    unsigned number_ = 0;
    ThreadNote note_{"works on the menus"};
};
UiTask g_uiTask;

// ---------------------------------------------------------------- asking for a look at the menus, once a frame
// Not from the key thread. SKSE holds the lock of its UI tasks while it runs them, and adding one waits for that lock;
// the key thread has the game's lock on key presses meanwhile. A UI task of any mod that needs that one would stop the
// game for good. SKSE's other tasks run on the game's worker threads while you play, so they are no better. A thread of
// our own holds nothing, and nobody waits for it.

SKSETaskInterface* g_tasks = nullptr;
HANDLE g_frame = nullptr;  // set once a frame

DWORD WINAPI Ask(void*) {
    while (WaitForSingleObject(g_frame, INFINITE) == WAIT_OBJECT_0) {
        if (!UIManager::GetSingleton()) continue;  // SKSE would drop the task
        {
            std::lock_guard<std::mutex> lock(g_between);
            if (g_uiTaskWaits) continue;
            g_uiTaskWaits = true;
        }
        g_tasks->AddUITask(&g_uiTask);
    }
    return 0;
}

bool StartAsking() {
    g_frame = CreateEventW(nullptr, FALSE, FALSE, nullptr);
    const HANDLE thread = g_frame ? CreateThread(nullptr, 0, Ask, nullptr, 0, nullptr) : nullptr;
    if (thread) CloseHandle(thread);
    return thread != nullptr;
}

// ---------------------------------------------------------------- key presses

class Listener : public BSTEventSink<InputEvent> {
public:
    // Called once a frame, with the frame's key presses if there were any.
    EventResult ReceiveEvent(InputEvent** events, InputEventDispatcher*) override {
        if (!events) return kEvent_Continue;
        Work(events);
        SetEvent(g_frame);
        return kEvent_Continue;
    }

private:
    ThreadNote note_{"brings the keys"};
    bool overlapped_ = false;
    bool changed_ = true;  // something the menus don't show yet
    ULONGLONG next_ = 0;

    void Work(InputEvent** events) {
        std::lock_guard<std::mutex> lock(g_mutex);
        note_.Here();
        if (g_drawing && !overlapped_) overlapped_ = true, Log("keys come while the menus are being worked on");
        g_game.Look();
        const auto before = g_hotkeys.All();
        for (InputEvent** at = events; *at;) {
            InputEvent* event = *at;
            auto* button = event->eventType == InputEvent::kEventType_Button ? static_cast<ButtonEvent*>(event) : nullptr;
            if (button && (button->flags == 0 || button->timer == 0)) changed_ = true;  // a key went down or up
            if (button && (Arranges(button) || IsOurs(button)))
                *at = event->next;  // take it out of this frame's list: the game's favorites hotkey must not fire too
            else
                at = &event->next;
        }
        g_hotkeys.OnFrame(g_game, GetTickCount64() / 1000.0);
        g_presses.Send(events);
        const Place place = g_game.Where();
        if (place != Place::MagicMenu) g_arranger.Stop();
        if (!(g_hotkeys.All() == before)) changed_ = true;
        // Twenty times a second is enough to see a spell charge; a key press shows at once.
        if (g_game.Loading() || (!changed_ && GetTickCount64() < next_)) return;
        changed_ = false, next_ = GetTickCount64() + 50;
        Wish wish = Wanted(place);
        std::lock_guard<std::mutex> between(g_between);
        std::swap(wish, g_wish);
    }

    static Wish Wanted(Place place) {
        Wish wish;
        wish.draw = true, wish.place = place;
        if (place == Place::MagicMenu || place == Place::FavoritesMenu)
            for (const auto& entry : g_hotkeys.All()) wish.labels[entry.second.form] = g_hotkeys.LabelOf(g_game, entry.second.form);
        if (place == Place::MagicMenu && g_arranger.On()) {
            wish.arranging = true, wish.columns = g_spots.Columns(), wish.marked = g_arranger.Marked();
            wish.tiles = TilesToArrange(g_game, g_hotkeys, g_spots, g_arranger), wish.rest = WithoutSpot(g_hotkeys, g_spots);
        } else if (place == Place::MagicMenu || place == Place::Playing) {
            wish.tiles = TilesToPlay(g_game, g_hotkeys, g_spots);
        }
        return wish;
    }

    std::set<Key> taken_;  // keys that went down while arranging: ours until they are up again, also after it

    static Key KeyOf(const ButtonEvent* event) {
        return event->deviceType == kDeviceType_Mouse ? kMouse + event->keyMask : event->keyMask;
    }

    // Arranging takes every key and mouse button, so that the menu under it stays as it is.
    bool Arranges(const ButtonEvent* event) {
        if (event->deviceType != kDeviceType_Keyboard && event->deviceType != kDeviceType_Mouse) return false;
        const Key key = KeyOf(event);
        if (event->flags == 0) return taken_.erase(key) != 0;
        if (event->timer != 0) return taken_.count(key) != 0;
        taken_.erase(key);
        if (g_game.Where() != Place::MagicMenu) return false;
        const Seen& menu = g_game.Menus();
        const bool click = key == kMouse && menu.window;
        if (!g_arranger.On()) {
            if (key != kHome && !(click && menu.window->Has(menu.mouseX, menu.mouseY))) return false;
            g_arranger.Start(g_spots);
        } else if (click) {
            const int spot = menu.window->SpotAt(menu.mouseX, menu.mouseY);
            if (spot >= 0) g_arranger.Mark(g_spots, spot);
        } else if (g_arranger.OnKey(g_spots, key)) {
            SaveSpots();
        }
        taken_.insert(key);
        return true;
    }

    static bool IsOurs(const ButtonEvent* event) {
        static_assert(offsetof(ButtonEvent, keyMask) == 0x20 && offsetof(ButtonEvent, timer) == 0x2C, "ButtonEvent");
        if (event->deviceType != kDeviceType_Keyboard && event->deviceType != kDeviceType_Mouse) return false;
        memcpy(g_presses.real, event, sizeof(ButtonEvent));
        return g_hotkeys.OnButton(g_game, {KeyOf(event), event->flags != 0, event->timer});
    }
};

Listener g_listener;

// Same layout as SKSE's EventDispatcher, whose lists are private.
struct SinkLists {
    tArray<void*> sinks, toAdd, toRemove;
    SimpleLock lock;
};
static_assert(offsetof(SinkLists, lock) == 0x48, "EventDispatcher");

void Listen() {
    InputEventDispatcher* dispatcher = InputEventDispatcher::GetSingleton();
    if (!dispatcher) {
        Log("ERROR: no input dispatcher; hotkeys are off");
        return;
    }
    if (!StartAsking()) {
        Log("ERROR: no thread to ask for the menus (%lu); hotkeys are off", GetLastError());
        return;
    }
    const char* controls[] = {"Right Attack/Block", "Left Attack/Block", "Shout"};  // by Hand
    for (int i = 0; i < 3; i++) g_presses.controls[i] = BSFixedString(controls[i]).data;  // never released: kept for good
    dispatcher->AddEventSink(&g_listener);
    // Listeners are called in order and the game's own came first; go before them, or taking an event out is too late.
    auto* lists = reinterpret_cast<SinkLists*>(dispatcher);
    SimpleLocker locker(&lists->lock);
    for (UInt32 i = 0; i < lists->sinks.count; i++) {
        if (lists->sinks.entries[i] != &g_listener) continue;
        for (; i > 0; i--) lists->sinks.entries[i] = lists->sinks.entries[i - 1];
        lists->sinks.entries[0] = &g_listener;
        Log("listening, first of %u", lists->sinks.count);
        return;
    }
    Log("ERROR: not first in line for key presses; 1-8 may also use the game's favorites hotkeys");
}

// ---------------------------------------------------------------- saved with each save game (SKSE co-save)

constexpr UInt32 kPluginId = 'SPHK', kRecord = 'KEYS', kRecordVersion = 2;

void Forget(SKSESerializationInterface*) {
    std::lock_guard<std::mutex> lock(g_mutex);
    g_hotkeys.Clear();
    Wish none;  // what waits to be drawn is about another character
    std::lock_guard<std::mutex> between(g_between);
    std::swap(none, g_wish);
}

void Save(SKSESerializationInterface* save) {
    std::lock_guard<std::mutex> lock(g_mutex);
    if (!save->OpenRecord(kRecord, kRecordVersion)) return;
    for (const auto& entry : g_hotkeys.All()) {
        const UInt32 item[3] = {entry.first, entry.second.form, entry.second.left};
        save->WriteRecordData(item, sizeof(item));
    }
}

void Load(SKSESerializationInterface* save) {
    std::lock_guard<std::mutex> lock(g_mutex);
    g_hotkeys.Clear();
    UInt32 type, version, length;
    while (save->GetNextRecordInfo(&type, &version, &length)) {
        if (type != kRecord || version != kRecordVersion) continue;
        UInt32 item[3];
        for (; length >= sizeof(item); length -= sizeof(item)) {
            if (save->ReadRecordData(item, sizeof(item)) != sizeof(item)) break;
            UInt32 form = 0;  // the load order may have changed since the save
            if (save->ResolveFormId(item[1], &form)) g_hotkeys.Set(item[0], {form, item[2] != 0});
        }
    }
    Log("save loaded: %u hotkeys", static_cast<UInt32>(g_hotkeys.All().size()));
}

void OnMessage(SKSEMessagingInterface::Message* message) {
    if (message->type == SKSEMessagingInterface::kMessage_DataLoaded) Listen();
}

}  // namespace

extern "C" {

__declspec(dllexport) SKSEPluginVersionData SKSEPlugin_Version = {
    SKSEPluginVersionData::kVersion,
    1,
    "Spell Hotkeys",
    "Skyrim Co-op",
    "",
    0,
    0,
    {RUNTIME_VERSION_1_6_1170, 0},  // fixed addresses: SKSE must refuse any other game version
    0,
};

__declspec(dllexport) bool SKSEPlugin_Load(const SKSEInterface* skse) {
    OpenLog();
    LoadSpots();
    const PluginHandle plugin = skse->GetPluginHandle();
    auto* messaging = static_cast<SKSEMessagingInterface*>(skse->QueryInterface(kInterface_Messaging));
    auto* save = static_cast<SKSESerializationInterface*>(skse->QueryInterface(kInterface_Serialization));
    g_tasks = static_cast<SKSETaskInterface*>(skse->QueryInterface(kInterface_Task));
    if (!messaging || !save || !g_tasks || !messaging->RegisterListener(plugin, "SKSE", OnMessage)) {
        Log("ERROR: SKSE's messaging, save or task interface is missing");
        return false;
    }
    save->SetUniqueID(plugin, kPluginId);
    save->SetRevertCallback(plugin, Forget);
    save->SetSaveCallback(plugin, Save);
    save->SetLoadCallback(plugin, Load);
    Log("Spell Hotkeys 2 loaded");
    return true;
}
}
