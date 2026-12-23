// Spell Hotkeys: an SKSE plugin for Skyrim SE 1.6.1170. hotkeys.h decides what a key press does; this file
// connects it to the game. Built by tools/spell_hotkeys.py against the SKSE source in MO2/downloads.
//
// Co-op: spells go through the game's own equip functions, the ones Skyrim Together watches to tell the other
// player what you hold. It reads the hand slot without checking it, so never pass an empty slot.
#include "skse64/GameAPI.h"
#include "skse64/GameData.h"
#include "skse64/GameForms.h"
#include "skse64/GameInput.h"
#include "skse64/GameMenus.h"
#include "skse64/GameObjects.h"
#include "skse64/GameReferences.h"
#include "skse64/PluginAPI.h"
#include "skse64/ScaleformMovie.h"
#include "skse64/ScaleformValue.h"
#include "skse64_common/skse_version.h"

#include <ShlObj.h>
#include <cstdarg>
#include <cstddef>
#include <mutex>

#include "hotkeys.h"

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

static_assert(offsetof(InputManager, unk108) == 0x108, "control context stack");
static_assert(offsetof(InputManager, unk120) == 0x120, "enabled control groups");
static_assert(offsetof(InputManager, allowTextInput) == 0x128, "text entry counter");

// ---------------------------------------------------------------- log (Documents\My Games\...\SKSE\SpellHotkeys.log)

FILE* g_log = nullptr;

void OpenLog() {
    PWSTR documents = nullptr;
    if (SUCCEEDED(SHGetKnownFolderPath(FOLDERID_Documents, 0, nullptr, &documents))) {
        const std::wstring path =
            std::wstring(documents) + L"\\My Games\\Skyrim Special Edition\\SKSE\\SpellHotkeys.log";
        g_log = _wfsopen(path.c_str(), L"w", _SH_DENYWR);
    }
    CoTaskMemFree(documents);
}

void Log(const char* format, ...) {
    if (!g_log) return;
    va_list args;
    va_start(args, format);
    vfprintf(g_log, format, args);
    va_end(args);
    fputc('\n', g_log);
    fflush(g_log);
}

// ---------------------------------------------------------------- the game, as hotkeys.h sees it

bool IsOpen(const char* menu) {
    BSFixedString name(menu);
    const bool open = MenuManager::GetSingleton()->IsMenuOpen(&name);
    name.Release();
    return open;
}

class Skyrim : public Game {
public:
    Place Where() override {
        const InputManager* input = InputManager::GetSingleton();
        MenuManager* menus = MenuManager::GetSingleton();
        if (!input || !menus || !*g_thePlayer) return Place::Elsewhere;
        if (input->allowTextInput != 0) return Place::Elsewhere;  // typing in a search box
        const auto& contexts = reinterpret_cast<const tArray<UInt32>&>(input->unk108);
        if (!contexts.entries || contexts.count == 0) return Place::Elsewhere;
        // The last context is the active one. With Skyrim Souls the game keeps running behind an open menu, so
        // "not paused" would not mean "playing".
        if (contexts.entries[contexts.count - 1] == InputManager::kContext_Gameplay) {
            const bool enabled = (input->unk120 & kFavoritesControls) == kFavoritesControls;  // off in beast form
            return enabled && !(*g_thePlayer)->IsDead(1) ? Place::Playing : Place::Elsewhere;
        }
        if (IsOpen("Console") || IsOpen("MessageBoxMenu")) return Place::Elsewhere;
        if (IsOpen("MagicMenu")) return Place::MagicMenu;
        if (IsOpen("FavoritesMenu")) return Place::FavoritesMenu;
        return Place::Elsewhere;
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

    FormId Highlighted(Place menu) override {
        const bool magic = menu == Place::MagicMenu;
        BSFixedString name(magic ? "MagicMenu" : "FavoritesMenu");
        GFxMovieView* view = MenuManager::GetSingleton()->GetMovieView(&name);
        name.Release();
        if (!view) return 0;
        // SkyUI's lists; SKSE adds formId to every entry
        GFxValue value;
        const bool found = view->GetVariable(
            &value, magic ? "_root.Menu_mc.inventoryLists.itemList.selectedEntry.formId"
                          : "_root.MenuHolder.Menu_mc.itemList.selectedEntry.formId");
        if (!found || value.GetType() != GFxValue::kType_Number) return 0;
        return static_cast<FormId>(static_cast<UInt64>(value.GetNumber()));
    }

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

    bool InRightHand(FormId id) override {
        const ActorProcessManager* process = (*g_thePlayer)->processManager;
        const TESForm* held = process ? process->equippedObject[ActorProcessManager::kEquippedHand_Right] : nullptr;
        return held && held->formID == id;
    }

    void Equip(FormId id, Slot slot) override {
        TESForm* form = LookupFormByID(id);
        EquipManager* manager = EquipManager::GetSingleton();
        if (!form || !manager) return;
        if (form->formType == kFormType_Shout) {
            g_equipShout(manager, *g_thePlayer, static_cast<TESShout*>(form));
            return;
        }
        auto* spell = static_cast<SpellItem*>(form);
        BGSEquipSlot* where = slot == Slot::Right  ? GetRightHandSlot()
                              : slot == Slot::Left ? GetLeftHandSlot()
                                                   : spell->equipType.equipSlot;
        if (where) g_equipSpell(manager, *g_thePlayer, spell, where);
    }

    void Say(const std::string& text) override {
        Log("%s", text.c_str());
        g_notify(text.c_str(), nullptr, true);
    }
};

Skyrim g_game;
Hotkeys g_hotkeys;
std::mutex g_mutex;  // the game may write a save from another thread

// ---------------------------------------------------------------- key presses

class Listener : public BSTEventSink<InputEvent> {
public:
    EventResult ReceiveEvent(InputEvent** events, InputEventDispatcher*) override {
        if (!events) return kEvent_Continue;
        for (InputEvent** at = events; *at;) {
            InputEvent* event = *at;
            if (event->eventType == InputEvent::kEventType_Button && IsOurs(static_cast<ButtonEvent*>(event)))
                *at = event->next;  // take it out of this frame's list: the game's favorites hotkey must not fire too
            else
                at = &event->next;
        }
        return kEvent_Continue;
    }

private:
    static bool IsOurs(const ButtonEvent* event) {
        static_assert(offsetof(ButtonEvent, keyMask) == 0x20 && offsetof(ButtonEvent, timer) == 0x2C, "ButtonEvent");
        if (event->deviceType != kDeviceType_Keyboard && event->deviceType != kDeviceType_Mouse) return false;
        const Key key = event->deviceType == kDeviceType_Mouse ? kMouse + event->keyMask : event->keyMask;
        std::lock_guard<std::mutex> lock(g_mutex);
        return g_hotkeys.OnButton(g_game, {key, event->flags != 0, event->timer});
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

constexpr UInt32 kPluginId = 'SPHK', kRecord = 'KEYS', kRecordVersion = 1;

void Forget(SKSESerializationInterface*) {
    std::lock_guard<std::mutex> lock(g_mutex);
    g_hotkeys.Clear();
}

void Save(SKSESerializationInterface* save) {
    std::lock_guard<std::mutex> lock(g_mutex);
    if (!save->OpenRecord(kRecord, kRecordVersion)) return;
    for (const auto& entry : g_hotkeys.All()) {
        const UInt32 pair[2] = {entry.first, entry.second};
        save->WriteRecordData(pair, sizeof(pair));
    }
}

void Load(SKSESerializationInterface* save) {
    std::lock_guard<std::mutex> lock(g_mutex);
    g_hotkeys.Clear();
    UInt32 type, version, length;
    while (save->GetNextRecordInfo(&type, &version, &length)) {
        if (type != kRecord || version != kRecordVersion) continue;
        UInt32 pair[2];
        for (; length >= sizeof(pair); length -= sizeof(pair)) {
            if (save->ReadRecordData(pair, sizeof(pair)) != sizeof(pair)) break;
            UInt32 form = 0;  // the load order may have changed since the save
            if (save->ResolveFormId(pair[1], &form)) g_hotkeys.Set(pair[0], form);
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
    const PluginHandle plugin = skse->GetPluginHandle();
    auto* messaging = static_cast<SKSEMessagingInterface*>(skse->QueryInterface(kInterface_Messaging));
    auto* save = static_cast<SKSESerializationInterface*>(skse->QueryInterface(kInterface_Serialization));
    if (!messaging || !save || !messaging->RegisterListener(plugin, "SKSE", OnMessage)) {
        Log("ERROR: SKSE's messaging or save interface is missing");
        return false;
    }
    save->SetUniqueID(plugin, kPluginId);
    save->SetRevertCallback(plugin, Forget);
    save->SetSaveCallback(plugin, Save);
    save->SetLoadCallback(plugin, Load);
    Log("Spell Hotkeys 1 loaded");
    return true;
}
}
