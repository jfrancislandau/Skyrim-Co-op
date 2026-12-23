// Loads the finished SpellHotkeys.dll into a pretend Skyrim and presses keys. spell_hotkeys.py builds and runs it
// on every build, before the DLL is written to the mod: test_spell_hotkeys_dll.exe <dll>
//
// The DLL finds the game at fixed distances from the program it is loaded in, so this program keeps a large empty
// block there and puts pretend functions and objects at the game's own addresses. Every offset below is written
// out by hand (from CommonLibSSE's published layouts), not taken from the headers the DLL is built with.
#include "skse64/PluginAPI.h"

#include <cstdio>
#include <map>
#include <set>
#include <string>
#include <vector>

static int g_failed = 0, g_checks = 0;
#define CHECK(what)                                                   \
    do {                                                              \
        ++g_checks;                                                   \
        if (!(what)) {                                                \
            ++g_failed;                                               \
            printf("FAILED line %d: %s\n", __LINE__, #what);          \
        }                                                             \
    } while (0)

static char g_world[0x3400000];  // the pretend game's code and data
static char* const g_base = reinterpret_cast<char*>(GetModuleHandle(nullptr));

template <typename T> T& At(void* object, size_t offset) { return *reinterpret_cast<T*>(static_cast<char*>(object) + offset); }
static char* Address(size_t rva) {
    char* at = g_base + rva;
    if (at < g_world || at + 16 > g_world + sizeof(g_world)) printf("address %zx is outside the pretend game\n", rva), exit(2);
    return at;
}
template <typename F> void Function(size_t rva, F* target) {  // mov rax, target; jmp rax
    char* at = Address(rva);
    memcpy(at, "\x48\xB8", 2), memcpy(at + 2, &target, 8), memcpy(at + 10, "\xFF\xE0", 2);
}
static void Pointer(size_t rva, void* object) { *reinterpret_cast<void**>(Address(rva)) = object; }
template <size_t N> struct Object { alignas(16) char bytes[N] = {}; operator void*() { return bytes; } };

// ---------------------------------------------------------------- the pretend game's objects

static Object<0x140> g_input, g_context, g_dispatcher, g_equipManager;
static Object<0x200> g_menus;
static Object<0x1000> g_player, g_process;
static Object<0x100> g_right, g_left, g_voice, g_bothHands, g_flames, g_blizzard, g_power, g_ability, g_shout, g_sword;
static Object<0x40> g_magicMenu, g_favoritesMenu, g_view;
static void* g_sinks[4];
static UInt32 g_contexts[4] = {1, 0};  // the last one counts: something under it must not matter
static std::set<std::string> g_strings, g_open;
static std::map<UInt32, void*> g_forms;
static std::vector<std::string> g_said;
static std::vector<std::pair<UInt32, void*>> g_equipped;  // form, slot
static std::string g_path;
static double g_highlighted = 0;
static bool g_dead = false, g_knows = true;

static const char* Text(const char* s) { return g_strings.insert(s).first->c_str(); }
static void** StringCtor(void** self, const char* s) { *self = const_cast<char*>(Text(s)); return self; }
static void StringRelease(void**) {}
static void Crc(UInt32* out, UInt64) { *out = 0; }
static void AddSink(void* dispatcher, void* sink) { g_sinks[At<UInt32>(dispatcher, 0x10)++] = sink; }
static bool IsMenuOpen(void*, const char** name) { return g_open.count(*name) != 0; }
static void* LookupForm(UInt32 id) { return g_forms.count(id) ? g_forms[id] : nullptr; }
static void* RightSlot() { return g_right; }
static void* LeftSlot() { return g_left; }
static bool HasSpell(void* player, void*) { return player == g_player && g_knows; }
static void Notify(const char* text, const char*, bool) { g_said.push_back(text); }
static void EquipSpell(void* manager, void* player, void* spell, void* slot) {
    CHECK(manager == g_equipManager && player == g_player && slot != nullptr);  // no slot crashes Skyrim Together
    g_equipped.push_back({At<UInt32>(spell, 0x14), slot});
    if (slot == g_left || slot == g_right) At<void*>(g_process, slot == g_left ? 0xF0 : 0xF8) = spell;
}
static void EquipShout(void*, void* player, void* shout) {
    CHECK(player == g_player);
    g_equipped.push_back({At<UInt32>(shout, 0x14), nullptr});
}
static bool IsDead(void*, UInt8) { return g_dead; }
static bool GetVariable(void*, void* value, const char* path) {
    g_path = path;
    At<UInt32>(value, 0x08) = 3, At<double>(value, 0x10) = g_highlighted;  // a number
    return true;
}
static void Unexpected() { printf("the DLL called a game function this test doesn't have\n"), exit(2); }

static void Form(void* form, UInt32 id, UInt8 type, const char* name, size_t nameAt) {
    At<UInt32>(form, 0x14) = id, At<UInt8>(form, 0x1A) = type, At<const char*>(form, nameAt) = Text(name);
    g_forms[id] = form;
}
static void Spell(void* form, UInt32 id, const char* name, void* slot, UInt32 type) {
    Form(form, id, 22, name, 0x38);
    At<void*>(form, 0x98) = slot, At<UInt32>(form, 0xC8) = type;
}

static void BuildWorld() {
    DWORD old;
    VirtualProtect(g_world, sizeof(g_world), PAGE_EXECUTE_READWRITE, &old);
    Pointer(0x030FC678, g_equipManager), Pointer(0x0315CEA0, g_dispatcher), Pointer(0x030FDA10, g_input);
    Pointer(0x020F6A00, g_menus), Pointer(0x031874F8, g_player);
    Function(0x00CEC5D0, StringCtor), Function(0x00CED9A0, StringRelease), Function(0x00CC8460, Crc);
    Function(0x005DC8C0, AddSink), Function(0x00FA37B0, IsMenuOpen), Function(0x001E01A0, LookupForm);
    Function(0x00388980, RightSlot), Function(0x00388970, LeftSlot), Function(0x006C4C50, HasSpell);
    Function(0x0097A5E0, Notify), Function(0x006C9A00, EquipSpell), Function(0x006C9AE0, EquipShout);

    static void* playerCalls[0x130];
    static void* viewCalls[0x50];
    for (void*& call : playerCalls) call = Unexpected;
    for (void*& call : viewCalls) call = Unexpected;
    playerCalls[0x99] = IsDead, viewCalls[0x11] = GetVariable;
    At<void*>(g_player, 0) = playerCalls, At<void*>(g_view, 0) = viewCalls;
    At<void*>(g_player, 0xF8) = g_process;

    // two listeners the game put there first
    At<void*>(g_dispatcher, 0) = g_sinks, At<UInt32>(g_dispatcher, 8) = 4, At<UInt32>(g_dispatcher, 0x10) = 2;
    g_sinks[0] = g_player, g_sinks[1] = g_view;

    static struct { const char* name; UInt32 button, pad[3]; } keys[] = {{Text("Hotkey1"), 2}, {Text("Hotkey2"), 3}},
                                                               mouse[] = {{Text("Sprint"), 4}};
    static_assert(sizeof(keys[0]) == 0x18, "control mapping");
    At<void*>(g_input, 0x60) = g_context;
    At<void*>(g_context, 0x00) = keys, At<UInt32>(g_context, 0x10) = 2;
    At<void*>(g_context, 0x18) = mouse, At<UInt32>(g_context, 0x28) = 1;
    At<void*>(g_input, 0x108) = g_contexts, At<UInt32>(g_input, 0x118) = 2;
    At<UInt32>(g_input, 0x120) = 0xFFFFFFFF;

    static void* table[2][4] = {{(void*)Text("MagicMenu"), g_magicMenu, nullptr, table[1]},
                                {(void*)Text("FavoritesMenu"), g_favoritesMenu, nullptr, g_world}};
    At<UInt32>(g_menus, 0x128 + 0x0C) = 1, At<void*>(g_menus, 0x128 + 0x18) = g_world;
    At<void*>(g_menus, 0x128 + 0x28) = table;
    At<void*>(g_magicMenu, 0x10) = g_view, At<void*>(g_favoritesMenu, 0x10) = g_view;

    At<UInt32>(g_bothHands, 0x14) = 0x13F45;
    Spell(g_flames, 0x12FCD, "Flames", g_right, 0), Spell(g_blizzard, 0x7E8E4, "Blizzard", g_bothHands, 0);
    Spell(g_power, 0xCDB70, "Battle Cry", g_voice, 2), Spell(g_ability, 0xABCDE, "Ability", g_voice, 4);
    Form(g_shout, 0xFE013E07, 119, "Unrelenting Force", 0x28), Form(g_sword, 0x12EB7, 41, "Iron Sword", 0x28);
}

// ---------------------------------------------------------------- pretend SKSE

static SKSEMessagingInterface::EventCallback g_onMessage;
static SKSESerializationInterface::EventCallback g_onRevert, g_onSave, g_onLoad;
static std::vector<char> g_record;
static size_t g_readAt;
static bool g_recordRead;

static SKSEMessagingInterface g_messaging;
static SKSESerializationInterface g_serialization;
static void* QueryInterface(UInt32 id) {
    return id == kInterface_Messaging ? (void*)&g_messaging : id == kInterface_Serialization ? (void*)&g_serialization : nullptr;
}

static void BuildSkse(SKSEInterface& skse) {
    skse.runtimeVersion = 0x01064920;
    skse.QueryInterface = QueryInterface;
    skse.GetPluginHandle = [] { return PluginHandle(1); };
    g_messaging.RegisterListener = [](PluginHandle, const char*, SKSEMessagingInterface::EventCallback f) { g_onMessage = f; return true; };
    auto& s = g_serialization;
    s.SetUniqueID = [](PluginHandle, UInt32) {};
    s.SetRevertCallback = [](PluginHandle, SKSESerializationInterface::EventCallback f) { g_onRevert = f; };
    s.SetSaveCallback = [](PluginHandle, SKSESerializationInterface::EventCallback f) { g_onSave = f; };
    s.SetLoadCallback = [](PluginHandle, SKSESerializationInterface::EventCallback f) { g_onLoad = f; };
    s.OpenRecord = [](UInt32, UInt32) { g_record.clear(); return true; };
    s.WriteRecordData = [](const void* p, UInt32 n) { g_record.insert(g_record.end(), (const char*)p, (const char*)p + n); return true; };
    s.GetNextRecordInfo = [](UInt32* type, UInt32* version, UInt32* length) {
        *type = 'KEYS', *version = 1, *length = UInt32(g_record.size()), g_readAt = 0;
        return !std::exchange(g_recordRead, true);
    };
    s.ReadRecordData = [](void* p, UInt32 n) { memcpy(p, &g_record[g_readAt], n), g_readAt += n; return n; };
    s.ResolveFormId = [](UInt32 id, UInt32* out) {  // the shout's light plugin moved; the power's plugin is gone
        *out = id == 0xFE013E07 ? 0xFE022E07 : id;
        return id != 0xCDB70;
    };
}

static HRESULT WINAPI NoDocuments(const GUID&, DWORD, HANDLE, PWSTR* path) { *path = nullptr; return E_FAIL; }
static void KeepLogAway(HMODULE dll) {  // the DLL logs to Documents: hide that folder from it
    auto* base = reinterpret_cast<char*>(dll);
    auto* nt = reinterpret_cast<IMAGE_NT_HEADERS*>(base + reinterpret_cast<IMAGE_DOS_HEADER*>(base)->e_lfanew);
    auto* lib = reinterpret_cast<IMAGE_IMPORT_DESCRIPTOR*>(base + nt->OptionalHeader.DataDirectory[1].VirtualAddress);
    const FARPROC real = GetProcAddress(GetModuleHandleA("shell32.dll"), "SHGetKnownFolderPath");
    for (; lib->Name; lib++)
        for (auto* entry = reinterpret_cast<FARPROC*>(base + lib->FirstThunk); *entry; entry++) {
            if (*entry != real) continue;
            DWORD old;
            VirtualProtect(entry, 8, PAGE_READWRITE, &old);
            *entry = reinterpret_cast<FARPROC>(NoDocuments);
            return;
        }
    printf("could not redirect the log\n"), exit(2);
}

// ---------------------------------------------------------------- key presses

struct Event { char bytes[0x30] = {}; };
static Event Key(UInt32 device, UInt32 key, float value, float held) {
    Event e;
    At<UInt32>(&e, 0x08) = device, At<UInt32>(&e, 0x20) = key, At<float>(&e, 0x28) = value, At<float>(&e, 0x2C) = held;
    return e;
}
static Event Mouse(UInt32 button, float value, float held) { return Key(1, button, value, held); }
static Event Keyboard(UInt32 key, float value, float held) { return Key(0, key, value, held); }

// One frame: hand the events to the DLL as the game would, return how many are left for the game.
static size_t Frame(std::vector<Event> events) {
    void* head = nullptr;
    for (size_t i = events.size(); i-- > 0;) At<void*>(&events[i], 0x10) = head, head = &events[i];
    void* sink = g_sinks[0];
    const auto receive = reinterpret_cast<UInt32 (*)(void*, void**, void*)>((*static_cast<void***>(sink))[1]);
    CHECK(receive(sink, &head, g_dispatcher) == 0);
    size_t left = 0;
    for (void* e = head; e; e = At<void*>(e, 0x10)) left++;
    return left;
}
static size_t Press(Event (*device)(UInt32, float, float), UInt32 key, float seconds) {
    size_t left = Frame({device(key, 1, 0)});
    left += Frame({device(key, 1, seconds / 2)});
    left += Frame({device(key, 1, seconds)});
    return left + Frame({device(key, 0, seconds)});
}
static size_t Tap(Event (*device)(UInt32, float, float), UInt32 key) { return Press(device, key, 0.1f); }
static void Open(const char* menu, double highlighted) { g_open = {menu}, g_highlighted = highlighted, g_contexts[1] = 3; }
static void Close() { g_open.clear(), g_contexts[1] = 0; }
static std::string Said() { return g_said.empty() ? "" : g_said.back(); }

int main(int, char** args) {
    BuildWorld();
    SKSEInterface skse = {};
    BuildSkse(skse);
    const HMODULE dll = LoadLibraryA(args[1]);
    if (!dll) return printf("can't load %s (error %lu)\n", args[1], GetLastError()), 2;
    KeepLogAway(dll);
    CHECK(reinterpret_cast<_SKSEPlugin_Load>(GetProcAddress(dll, "SKSEPlugin_Load"))(&skse));
    CHECK(g_onMessage && g_onRevert && g_onSave && g_onLoad);
    if (g_failed) return 2;
    SKSEMessagingInterface::Message loaded = {"SKSE", SKSEMessagingInterface::kMessage_DataLoaded, 0, nullptr};
    g_onMessage(&loaded);
    CHECK(At<UInt32>(g_dispatcher, 0x10) == 3 && g_sinks[1] == g_player && g_sinks[2] == g_view);  // first, order kept

    CHECK(Frame({}) == 0);
    CHECK(Tap(Keyboard, 3) == 4 && Tap(Mouse, 3) == 4);  // nothing on them yet: the game gets every event

    // put spells on keys
    Open("MagicMenu", 0x12FCD);
    CHECK(Tap(Mouse, 3) == 4 && Said() == "Flames is now on Mouse 4");
    CHECK(g_path == "_root.Menu_mc.inventoryLists.itemList.selectedEntry.formId");
    Tap(Keyboard, 3);
    CHECK(Said() == "Flames is now on 2");
    g_highlighted = 0x7E8E4, Tap(Keyboard, 0x4E);
    CHECK(Said() == "Blizzard is now on Num +");
    g_highlighted = 0xCDB70, Tap(Keyboard, 0x4A);
    CHECK(Said() == "Battle Cry is now on Num -");
    g_highlighted = 0xFE013E07, Tap(Keyboard, 0x0B);  // a light plugin's id: the highest a menu can hand over
    CHECK(Said() == "Unrelenting Force is now on 0");
    g_highlighted = 0xABCDE, Tap(Keyboard, 0x0A);
    CHECK(Said() == "Only spells, powers and shouts can go on 9");
    Tap(Mouse, 4);
    CHECK(Said() == "Mouse 5 is already Sprint: change that in Settings > Controls first");
    At<UInt8>(g_input, 0x128) = 1, g_highlighted = 0x12FCD;  // typing in the search box
    const size_t said = g_said.size();
    Tap(Keyboard, 0x0A);
    At<UInt8>(g_input, 0x128) = 0;
    g_open.insert("MessageBoxMenu"), Tap(Keyboard, 0x0A);
    CHECK(g_said.size() == said && g_equipped.empty());
    Open("FavoritesMenu", 0x12EB7), Tap(Keyboard, 0x0A);
    CHECK(g_path == "_root.MenuHolder.Menu_mc.itemList.selectedEntry.formId");
    CHECK(Said() == "Only spells, powers and shouts can go on 9");
    Close();

    // use them
    using Equipped = std::vector<std::pair<UInt32, void*>>;
    const auto took = [](Equipped want) { const bool same = g_equipped == want; g_equipped.clear(); return same; };
    CHECK(Tap(Mouse, 3) == 0 && took({{0x12FCD, g_right}}));  // the game sees none of it
    CHECK(Tap(Keyboard, 3) == 0 && took({{0x12FCD, g_left}}));  // already in the right hand
    CHECK(Press(Keyboard, 3, 0.5f) == 0 && took({{0x12FCD, g_left}}));  // hold
    CHECK(Tap(Keyboard, 0x4E) == 0 && took({{0x7E8E4, g_right}}));
    CHECK(Tap(Keyboard, 0x4A) == 0 && took({{0xCDB70, g_voice}}));
    CHECK(Tap(Keyboard, 0x0B) == 0 && took({{0xFE013E07, nullptr}}));
    CHECK(Tap(Keyboard, 2) == 4 && took({}));  // 1 has no spell: still the game's favorites hotkey
    // ours first, in the middle and last among other events; mouse movement has no key
    Event move = Key(1, 0, 0, 0);
    At<UInt32>(&move, 0x0C) = 1, At<UInt32>(&move, 0x20) = 3;
    CHECK(Frame({Mouse(3, 1, 0), move, Keyboard(3, 1, 0), Keyboard(0x11, 1, 0), Keyboard(0x0B, 1, 0)}) == 2);
    Frame({Mouse(3, 0, 0.1f), Keyboard(3, 0, 0.1f), Keyboard(0x0B, 0, 0.1f)}), g_equipped.clear();

    // times the game would not let you change spells
    g_dead = true;
    CHECK(Tap(Mouse, 3) == 4 && took({}));
    g_dead = false, At<UInt32>(g_input, 0x120) = ~0x100u;  // beast form
    CHECK(Tap(Mouse, 3) == 4 && took({}));
    At<UInt32>(g_input, 0x120) = 0xFFFFFFFF, g_contexts[1] = 1;  // dialogue
    CHECK(Tap(Mouse, 3) == 4 && took({}));
    g_contexts[1] = 0, g_knows = false;
    CHECK(Tap(Mouse, 3) == 0 && took({}) && Said() == "You don't know Flames (Mouse 4)");
    g_knows = true;

    // save, start a new game, load with a changed load order
    g_onSave(&g_serialization);
    CHECK(g_record.size() == 5 * 8);
    g_onRevert(&g_serialization);
    CHECK(Tap(Mouse, 3) == 4 && took({}));
    static Object<0x100> movedShout;
    Form(movedShout, 0xFE022E07, 119, "Unrelenting Force", 0x28);
    g_onLoad(&g_serialization);
    CHECK(Tap(Mouse, 3) == 0 && Tap(Keyboard, 0x0B) == 0 && took({{0x12FCD, g_left}, {0xFE022E07, nullptr}}));
    CHECK(Tap(Keyboard, 0x4A) == 4);  // its plugin is gone, so the key is free

    printf("  %s in a pretend game: %d checks, %d failed\n", "SpellHotkeys.dll", g_checks, g_failed);
    return g_failed != 0;
}
