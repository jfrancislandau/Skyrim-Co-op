// Loads the finished SpellHotkeys.dll into a pretend Skyrim and presses keys. spell_hotkeys.py builds and runs it
// on every build, before the DLL is written to the mod: test_spell_hotkeys_dll.exe <dll>
//
// The DLL finds the game at fixed distances from the program it is loaded in, so this program keeps a large empty
// block there and puts pretend functions and objects at the game's own addresses. Every offset below is written
// out by hand (from CommonLibSSE's published layouts), not taken from the headers the DLL is built with.
//
// The game's menus stand one thread at a time, so every pretend menu function fails the test unless it is called from a
// UI task. Frame() is one frame on one thread; "two threads" near the end does it with real ones.
#include "skse64/PluginAPI.h"

#include <algorithm>
#include <atomic>
#include <cstdio>
#include <deque>
#include <functional>
#include <future>
#include <map>
#include <mutex>
#include <random>
#include <set>
#include <string>
#include <thread>
#include <vector>

#pragma comment(lib, "ole32.lib")

static std::atomic<int> g_failed{0}, g_checks{0};
#define CHECK(what)                                                                     \
    do {                                                                                \
        ++g_checks;                                                                     \
        if (!(what) && ++g_failed <= 40) printf("FAILED line %d: %s\n", __LINE__, #what); \
    } while (0)

// What this thread is doing for the game right now
enum class Doing { Else, Keys, Menus };
static thread_local Doing t_doing = Doing::Else;
struct Now {
    const Doing before = t_doing;
    explicit Now(Doing doing) { t_doing = doing; }
    ~Now() { t_doing = before; }
};
#define ONLY_IN_MENUS() CHECK(t_doing == Doing::Menus)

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
static Object<0x40> g_magicMenu, g_favoritesMenu, g_hudMenu, g_view, g_hudView;
static void* g_sinks[5];
static UInt32 g_contexts[4] = {1, 0};  // the last one counts: something under it must not matter
static std::set<std::string> g_strings, g_open;
static std::map<UInt32, void*> g_forms;
static std::vector<std::string> g_said;
static std::vector<std::pair<UInt32, void*>> g_equipped;  // form, slot
static std::string g_path;
static double g_highlighted = 0;
static Object<0x60> g_leftCaster, g_rightCaster;  // what each hand's spell is doing: +0x30
struct Row { double form; std::string text; bool number = true; const char* lent = nullptr; };
static std::vector<Row> g_rows;  // the open menu's list
static std::string g_listPath, g_card = "Flames";  // the name on the card beside the list
static int g_redrawn = 0, g_borrowed = 0;  // menu values the DLL holds and must give back
static std::atomic<ULONGLONG> g_clock{1000000};
static bool g_dead = false, g_knows = true;

static std::mutex g_stringsLock;
static const char* Text(const char* s) {
    std::lock_guard<std::mutex> lock(g_stringsLock);
    return g_strings.insert(s).first->c_str();
}
static void** StringCtor(void** self, const char* s) {
    // The table of menus is read by the DLL itself, so this is where it shows: it needs the menu's name for that
    if (strstr(s, "Menu") || !strcmp(s, "Console")) ONLY_IN_MENUS();
    *self = const_cast<char*>(Text(s));
    return self;
}
static void StringRelease(void**) {}
static void Crc(UInt32* out, UInt64) { *out = 0; }
static void AddSink(void* dispatcher, void* sink) { g_sinks[At<UInt32>(dispatcher, 0x10)++] = sink; }
// Something that happens once, in the middle of the DLL's work: at the n-th of its calls
class Interruption {
public:
    void Set(std::function<void()> what, int calls) { const std::lock_guard<std::mutex> lock(mutex_); what_ = std::move(what), calls_ = calls; }
    void Call() {
        std::function<void()> what;
        {
            const std::lock_guard<std::mutex> lock(mutex_);
            if (what_ && --calls_ < 0) what = std::exchange(what_, nullptr);
        }
        if (what) what();
    }

private:
    std::mutex mutex_;
    std::function<void()> what_;
    int calls_ = 0;
};
static Interruption g_meanwhile, g_whileAsking;  // while it works on the menus, while it asks SKSE for a UI task
static bool IsMenuOpen(void*, const char** name) { ONLY_IN_MENUS(); g_meanwhile.Call(); return g_open.count(*name) != 0; }
static void* LookupForm(UInt32 id) { CHECK(t_doing != Doing::Menus); return g_forms.count(id) ? g_forms[id] : nullptr; }
static void* RightSlot() { return g_right; }
static void* LeftSlot() { return g_left; }
static int g_asked = 0;
static bool HasSpell(void* player, void*) { CHECK(t_doing == Doing::Keys); ++g_asked; return player == g_player && g_knows; }
static void Notify(const char* text, const char*, bool) { CHECK(t_doing == Doing::Keys); g_said.push_back(text); }
static void EquipSpell(void* manager, void* player, void* spell, void* slot) {
    CHECK(t_doing == Doing::Keys);
    CHECK(manager == g_equipManager && player == g_player && slot != nullptr);  // no slot crashes Skyrim Together
    g_equipped.push_back({At<UInt32>(spell, 0x14), slot});
    if (slot == g_left || slot == g_right) At<void*>(g_process, slot == g_left ? 0xF0 : 0xF8) = spell;
    if (slot == g_voice) At<void*>(g_player, 0x1E8) = spell;
}
static void EquipShout(void*, void* player, void* shout) {
    CHECK(player == g_player);
    At<void*>(g_player, 0x1E8) = shout;
    g_equipped.push_back({At<UInt32>(shout, 0x14), nullptr});
}
static bool IsDead(void*, UInt8) { return g_dead; }
// Menu values: a number is 3, a text 4, an object 6, a list 7; 0x40 = borrowed from the menu. An object is a row + 1.
static void Borrow(void* value, UInt32 type, void* object) {
    At<void*>(value, 0) = g_view, At<UInt32>(value, 0x08) = type | 0x40, At<void*>(value, 0x10) = object, ++g_borrowed;
}

// The pretend menus as Flash movies: what the DLL creates in them, by path.
struct Movie {
    std::map<std::string, std::map<std::string, std::string>> clips;  // path -> its variables, as text
    std::vector<std::string> elements;                                // the HUD's list of its parts
    int drawn = 0;
};
static Movie g_hudMovie, g_menuMovie;
static int g_drawnInAll = 0;
static std::string g_hudMode = "All";
static double g_mouseX = 0, g_mouseY = 0;
// Measured in hudmenu.swf: the HUD's own clip stands in the middle of the stage, and in it the clip with the name of a
// place you enter. The game moves that one to the player's screen margin; the text is 356 to 4 left of it, 4 to 35 below.
static double g_hudX = 616.65, g_hudY = 475.45, g_placeName = 15;
static bool g_hudReady = true, g_stageKnown = true;
struct Area { double x, y, w, h; };
static Area g_visible = {0, 0, 1280, 720};
static Movie& MovieOf(void* view) { return view == g_hudView ? g_hudMovie : g_menuMovie; }
static std::string Before(const std::string& path) { return path.substr(0, path.rfind('.')); }
static std::string After(const std::string& path) { return path.substr(path.rfind('.') + 1); }
static void Remove(Movie& movie, const std::string& path) {
    for (auto at = movie.clips.begin(); at != movie.clips.end();)
        at = at->first == path || at->first.compare(0, path.size() + 1, path + ".") == 0 ? movie.clips.erase(at) : std::next(at);
}
static std::string Written(void* value) {  // a value of the DLL's own, as text
    switch (At<UInt32>(value, 0x08)) {
    case 2: return At<bool>(value, 0x10) ? "true" : "false";
    case 3: { char text[32]; sprintf_s(text, "%.10g", At<double>(value, 0x10)); return text; }
    case 4: return At<const char*>(value, 0x10);
    }
    CHECK(!"a plain value");
    return "";
}
static bool FlashCall(void* view, const std::string& path, void* result, char* args, UInt32 count) {
    Movie& movie = MovieOf(view);
    const std::string clip = Before(path), call = After(path), root = view == g_hudView ? "_root.HUDMovieBaseInstance" : "_root";
    if (call == "getNextHighestDepth") {
        CHECK(clip == root && result);
        At<UInt32>(result, 0x08) = 3, At<double>(result, 0x10) = 7;
        return true;
    }
    if (call == "push" || call == "CheckAgainstHudMode") {
        CHECK(view == g_hudView && count == 1 && clip == (call == "push" ? root + ".HudElements" : root));
        const std::string element = *At<std::string*>(args, 0x10);
        if (call == "push") movie.elements.push_back(element);
        else At<UInt32>(result, 0x08) = 2, At<bool>(result, 0x10) = movie.clips[element].count(g_hudMode) != 0;
        return true;
    }
    CHECK(clip == root ? call == "createEmptyMovieClip" : movie.clips.count(clip) == 1);  // it never touches what isn't its own
    if (call == "createEmptyMovieClip" || call == "createTextField") {
        CHECK(count == (call == "createTextField" ? 6u : 2u));
        const std::string made = clip + "." + Written(args), depth = Written(args + 0x18);
        for (auto& other : std::map<std::string, std::map<std::string, std::string>>(movie.clips))
            if (Before(other.first) == clip && other.second["depth"] == depth) Remove(movie, other.first);
        CHECK(movie.clips.count(made) == 0);
        movie.clips[made] = {{"depth", depth}, {"_x", "0"}, {"_visible", "true"}};
        return true;
    }
    if (call == "removeMovieClip") return Remove(movie, clip), true;
    const std::map<std::string, UInt32> drawing = {{"lineStyle", 3}, {"beginFill", 2}, {"moveTo", 2}, {"lineTo", 2}, {"endFill", 0}};
    CHECK(drawing.count(call) && drawing.at(call) == count);
    for (UInt32 i = 0; i < count; i++) CHECK(At<UInt32>(args + 0x18 * i, 0x08) == 3);
    if (call == "beginFill") movie.clips[clip]["fill"] = Written(args), ++movie.drawn, ++g_drawnInAll;
    if (call == "lineTo") {  // how far the drawing goes
        auto& own = movie.clips[clip];
        own["w"] = std::to_string((std::max)(atof(own["w"].c_str()), At<double>(args, 0x10)));
        own["h"] = std::to_string((std::max)(atof(own["h"].c_str()), At<double>(args + 0x18, 0x10)));
    }
    return true;
}
// "Mouse 4,right,Flames | 2,left,Healing": every part of the window that has text, with ! when it is filled gold
static std::string Window(Movie& movie, const std::string& parent) {
    const std::string clip = parent + ".CoopSpellButtons";
    if (!movie.clips.count(clip) || movie.clips[clip]["_visible"] == "false" || movie.clips[clip + ".window"]["_visible"] == "false") return "";
    std::string all;
    for (int i = 0; movie.clips.count(clip + ".window.part" + std::to_string(i)); i++) {
        const std::string part = clip + ".window.part" + std::to_string(i);
        std::string texts;
        for (int j = 0; j < 9; j++) {
            if (!movie.clips.count(part + ".text" + std::to_string(j))) continue;
            std::string html = movie.clips[part + ".text" + std::to_string(j)]["htmlText"], text;
            bool tag = false;
            for (const char c : html) { if (c == '<') tag = true; else if (c == '>') tag = false; else if (!tag) text += c; }
            texts += (texts.empty() ? "" : ",") + text;
        }
        if (!texts.empty()) all += (all.empty() ? "" : " | ") + texts + (movie.clips[part]["fill"] == "15122780" ? "!" : "");
    }
    return all;
}
static std::string Hud() { return Window(g_hudMovie, "_root.HUDMovieBaseInstance"); }
static std::string InMenu() { return Window(g_menuMovie, "_root"); }
// Where a window really is on the stage: its place in its parents', and what is drawn in it
static Area OnStage(Movie& movie, const std::string& parent, double x, double y) {
    const std::string holder = parent + ".CoopSpellButtons", window = holder + ".window";
    for (const std::string& clip : {holder, window}) x += atof(movie.clips[clip]["_x"].c_str()), y += atof(movie.clips[clip]["_y"].c_str());
    Area area = {x, y, 0, 0};
    CHECK(movie.clips[window]["_xscale"] == movie.clips[window]["_yscale"] && !movie.clips[holder].count("_xscale"));
    const double scale = atof(movie.clips[window]["_xscale"].c_str()) / 100;
    for (int i = 0; movie.clips.count(window + ".part" + std::to_string(i)); i++) {
        auto& part = movie.clips[window + ".part" + std::to_string(i)];
        CHECK(!part.count("_x") || part["_x"] == "0");
        area.w = (std::max)(area.w, atof(part["w"].c_str()) * scale), area.h = (std::max)(area.h, atof(part["h"].c_str()) * scale);
    }
    return area;
}
static Area HudWindow() { return OnStage(g_hudMovie, "_root.HUDMovieBaseInstance", g_hudX, g_hudY); }
static Area MenuWindow() { return OnStage(g_menuMovie, "_root", 0, 0); }
static bool Near(double a, double b) { return a - b < 0.01 && b - a < 0.01; }
static bool Inside(const Area& window) {  // the visible picture, left of SkyUI's active effects
    return window.w > 50 && window.h > 15 && window.x >= g_visible.x && window.y >= g_visible.y &&
           Near(window.x + window.w, g_visible.x + g_visible.w - 84) && window.y + window.h <= g_visible.y + g_visible.h;
}

static bool GetVariable(void* view, void* value, const char* path) {
    ONLY_IN_MENUS();
    g_meanwhile.Call();
    const std::string wanted = path;
    if (wanted == "_root._xmouse" || wanted == "_root._ymouse") {
        CHECK(view == g_view);
        At<UInt32>(value, 0x08) = 3, At<double>(value, 0x10) = wanted == "_root._xmouse" ? g_mouseX : g_mouseY;
        return true;
    }
    const std::map<std::string, double> hud = {{"_root.HUDMovieBaseInstance._x", g_hudX}, {"_root.HUDMovieBaseInstance._y", g_hudY},
                                               {"_root.HUDMovieBaseInstance.LocationLockBase._y", g_visible.y + g_placeName - g_hudY}};
    const std::map<std::string, double> stage = {{"_global.Stage.visibleRect.x", g_visible.x}, {"_global.Stage.visibleRect.y", g_visible.y},
                                                 {"_global.Stage.visibleRect.width", g_visible.w}, {"_global.Stage.visibleRect.height", g_visible.h}};
    if (hud.count(wanted) || stage.count(wanted)) {
        CHECK(stage.count(wanted) || view == g_hudView);
        if (!(stage.count(wanted) ? g_stageKnown : g_hudReady)) return false;
        At<UInt32>(value, 0x08) = 3, At<double>(value, 0x10) = stage.count(wanted) ? stage.at(wanted) : hud.at(wanted);
        return true;
    }
    if (wanted.find("CoopSpellButtons") != std::string::npos) {
        Movie& movie = MovieOf(view);
        if (movie.clips.count(wanted)) {
            static std::string lent;
            lent = wanted, Borrow(value, 8, &lent);
            return true;
        }
        if (!movie.clips.count(Before(wanted))) return false;
        CHECK(After(wanted) == "_x");
        At<UInt32>(value, 0x08) = 3, At<double>(value, 0x10) = atof(movie.clips[Before(wanted)]["_x"].c_str());
        return true;
    }
    CHECK(view == g_view);
    if (std::string(path).find("_entryList") != std::string::npos) {
        g_listPath = path;
        Borrow(value, 7, &g_rows);
        return true;
    }
    if (std::string(path) == "_root.Menu_mc.itemCard.ItemName.text") {
        static const char* lent;
        lent = g_card.c_str(), Borrow(value, 4, &lent);
        return true;
    }
    g_path = path;
    At<UInt32>(value, 0x08) = 3, At<double>(value, 0x10) = g_highlighted;
    return true;
}
static void SetVariable(void* view, const char* path, void* value, UInt32) {
    ONLY_IN_MENUS();
    if (std::string(path).find("CoopSpellButtons") != std::string::npos) {
        CHECK(MovieOf(view).clips.count(Before(path)) == 1);
        MovieOf(view).clips[Before(path)][After(path)] = Written(value);
        return;
    }
    CHECK(std::string(path) == "_root.Menu_mc.itemCard.ItemName.text" && At<UInt32>(value, 0x08) == 4);
    g_card = At<const char*>(value, 0x10);
}
static UInt32 ArraySize(void*, void* list) { ONLY_IN_MENUS(); CHECK(list == &g_rows); return UInt32(g_rows.size()); }
static bool GetElement(void*, void*, UInt32 i, void* value) { ONLY_IN_MENUS(); Borrow(value, 6, &g_rows[i]); return true; }
static bool GetMember(void*, void* row, const char* name, void* value, bool) {
    ONLY_IN_MENUS();
    Row& r = *static_cast<Row*>(row);
    if (!strcmp(name, "formId")) At<UInt32>(value, 0x08) = r.number ? 3 : 0, At<double>(value, 0x10) = r.form;
    else if (!strcmp(name, "text")) r.lent = r.text.c_str(), Borrow(value, 4, &r.lent);
    else return false;
    return true;
}
static bool SetMember(void*, void* row, const char* name, void* value, bool) {
    ONLY_IN_MENUS();
    CHECK(!strcmp(name, "text") && At<UInt32>(value, 0x08) == 4);
    static_cast<Row*>(row)->text = At<const char*>(value, 0x10);
    return true;
}
static void Release(void*, void*, void*) { ONLY_IN_MENUS(); --g_borrowed; }
static bool Invoke(void* view, const char* path, void* result, void* args, UInt32 count) {
    ONLY_IN_MENUS();
    g_meanwhile.Call();
    if (After(path) != "UpdateList") return FlashCall(view, path, result, static_cast<char*>(args), count);
    CHECK(count == 0 && std::string(path) == g_listPath.substr(0, g_listPath.rfind('.')) + ".UpdateList");
    ++g_redrawn;
    return true;
}
static ULONGLONG WINAPI Clock() { return g_clock; }
static Object<0x10> g_uiManager;
constexpr size_t kUiManager = 0x020F8950;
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
    Pointer(0x020F6A00, g_menus), Pointer(0x031874F8, g_player), Pointer(kUiManager, g_uiManager);
    Function(0x00CEC5D0, StringCtor), Function(0x00CED9A0, StringRelease), Function(0x00CC8460, Crc);
    Function(0x005DC8C0, AddSink), Function(0x00FA37B0, IsMenuOpen), Function(0x001E01A0, LookupForm);
    Function(0x00388980, RightSlot), Function(0x00388970, LeftSlot), Function(0x006C4C50, HasSpell);
    Function(0x0097A5E0, Notify), Function(0x006C9A00, EquipSpell), Function(0x006C9AE0, EquipShout);
    Function(0x00FAB360, ArraySize), Function(0x00FAB6E0, GetElement), Function(0x00FAB900, GetMember);
    Function(0x00FAE210, SetMember), Function(0x00FAC750, Release);

    static void* playerCalls[0x130];
    static void* viewCalls[0x50];
    for (void*& call : playerCalls) call = Unexpected;
    for (void*& call : viewCalls) call = Unexpected;
    playerCalls[0x99] = IsDead, viewCalls[0x11] = GetVariable, viewCalls[0x10] = SetVariable;
    viewCalls[0x17] = Invoke;  // MSVC puts overloads in reverse: 0x16 is the one with a format string
    At<void*>(g_player, 0) = playerCalls, At<void*>(g_view, 0) = At<void*>(g_hudView, 0) = viewCalls;
    At<void*>(g_player, 0xF8) = g_process;
    At<void*>(g_player, 0x1A8) = g_leftCaster, At<void*>(g_player, 0x1B0) = g_rightCaster;

    // two listeners the game put there first
    At<void*>(g_dispatcher, 0) = g_sinks, At<UInt32>(g_dispatcher, 8) = 5, At<UInt32>(g_dispatcher, 0x10) = 2;
    g_sinks[0] = g_player, g_sinks[1] = g_view;

    static struct { const char* name; UInt32 button, pad[3]; } keys[] = {{Text("Hotkey1"), 2}, {Text("Hotkey2"), 3}},
                                                               mouse[] = {{Text("Sprint"), 4}, {Text("Left Attack/Block"), 0}, {Text("Right Attack/Block"), 1}};
    static_assert(sizeof(keys[0]) == 0x18, "control mapping");
    At<void*>(g_input, 0x60) = g_context;
    At<void*>(g_context, 0x00) = keys, At<UInt32>(g_context, 0x10) = 2;
    At<void*>(g_context, 0x18) = mouse, At<UInt32>(g_context, 0x28) = 3;
    At<void*>(g_input, 0x108) = g_contexts, At<UInt32>(g_input, 0x118) = 2;
    At<UInt32>(g_input, 0x120) = 0xFFFFFFFF;

    static void* table[3][4] = {{(void*)Text("MagicMenu"), g_magicMenu, nullptr, table[1]},
                                {(void*)Text("FavoritesMenu"), g_favoritesMenu, nullptr, table[2]},
                                {(void*)Text("HUD Menu"), g_hudMenu, nullptr, g_world}};
    At<UInt32>(g_menus, 0x128 + 0x0C) = 1, At<void*>(g_menus, 0x128 + 0x18) = g_world;
    At<void*>(g_menus, 0x128 + 0x28) = table;
    At<void*>(g_magicMenu, 0x10) = g_view, At<void*>(g_favoritesMenu, 0x10) = g_view, At<void*>(g_hudMenu, 0x10) = g_hudView;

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

// SKSE's UI tasks, with its lock (Hooks_UI.cpp, and the same in the installed 2.2.8's code): it stays locked while they run
struct Task { virtual void Run() = 0; virtual void Dispose() = 0; };
static std::deque<Task*> g_uiTasks;
static std::recursive_mutex g_uiTasksLock;
static std::atomic<int> g_waiting{0};
static int g_looks = 0;
static void AddTask(void*) { CHECK(!"SKSE's other tasks: the game runs them on its worker threads"); }
static void AddUITask(void* task) {
    CHECK(t_doing != Doing::Keys);   // the key thread would wait here for every UI task of every mod
    CHECK(t_doing != Doing::Menus);  // SKSE goes on until no task is left: one that asks again would never end
    CHECK(*reinterpret_cast<void**>(Address(kUiManager)) != nullptr);  // SKSE drops the task, and nobody hears of it
    g_whileAsking.Call();
    std::lock_guard<std::recursive_mutex> lock(g_uiTasksLock);
    g_uiTasks.push_back(static_cast<Task*>(task));
    CHECK(++g_waiting == 1);  // never more than one
}
static std::function<void()> g_menuNews;  // a menu opens or closes: the game does that right before the UI tasks
static void Menus() {
    const Now now(Doing::Menus);
    if (g_menuNews) std::exchange(g_menuNews, nullptr)();
    std::lock_guard<std::recursive_mutex> lock(g_uiTasksLock);
    for (int count = 0; !g_uiTasks.empty();) {
        if (++count > 10) printf("FAILED: the UI tasks never end\n"), fflush(stdout), _exit(1);
        Task* task = g_uiTasks.front();
        g_uiTasks.pop_front(), --g_waiting, ++g_looks;
        task->Run(), task->Dispose();
        CHECK(g_borrowed == 0);  // no menu value is kept: the menu may be gone the next time
    }
}

static SKSEMessagingInterface g_messaging;
static SKSESerializationInterface g_serialization;
static SKSETaskInterface g_taskInterface = {2, reinterpret_cast<void (*)(TaskDelegate*)>(AddTask), reinterpret_cast<void (*)(UIDelegate_v1*)>(AddUITask)};
static void* QueryInterface(UInt32 id) {
    return id == kInterface_Messaging ? (void*)&g_messaging : id == kInterface_Serialization ? (void*)&g_serialization
         : id == kInterface_Task ? (void*)&g_taskInterface : nullptr;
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
        *type = 'KEYS', *version = 2, *length = UInt32(g_record.size()), g_readAt = 0;
        return !std::exchange(g_recordRead, true);
    };
    s.ReadRecordData = [](void* p, UInt32 n) { memcpy(p, &g_record[g_readAt], n), g_readAt += n; return n; };
    s.ResolveFormId = [](UInt32 id, UInt32* out) {  // the shout's light plugin moved; the power's plugin is gone
        *out = id == 0xFE013E07 ? 0xFE022E07 : id;
        return id != 0xCDB70;
    };
}

static std::wstring g_documents;  // an empty folder of the test's own
static HRESULT WINAPI Documents(const GUID&, DWORD, HANDLE, PWSTR* path) {
    const size_t size = (g_documents.size() + 1) * sizeof(wchar_t);
    *path = static_cast<PWSTR>(CoTaskMemAlloc(size));
    memcpy(*path, g_documents.c_str(), size);
    return S_OK;
}
static std::wstring SpotsFile() { return g_documents + L"\\My Games\\Skyrim Special Edition\\SKSE\\SpellHotkeys.ini"; }
static std::string Spots() {  // the last line of the player's file
    FILE* file = _wfsopen(SpotsFile().c_str(), L"rb", _SH_DENYNO);
    if (!file) return "no file";
    char text[4096];
    std::string all(text, fread(text, 1, sizeof(text), file));
    fclose(file);
    return all.substr(all.find("columns"));
}
static int Logged(const std::string& wanted) {  // how many lines of the DLL's log have this
    FILE* file = _wfsopen((g_documents + L"\\My Games\\Skyrim Special Edition\\SKSE\\SpellHotkeys.log").c_str(), L"rb", _SH_DENYNO);
    if (!file) return -1;
    std::string all;
    for (int c; (c = fgetc(file)) != EOF;)
        if (c != '\r') all += static_cast<char>(c);
    fclose(file);
    int count = 0;
    for (size_t at = 0; (at = all.find(wanted, at)) != std::string::npos; at++) count++;
    return count;
}
static void Replace(HMODULE dll, const char* library, const char* name, FARPROC ours) {  // an import of the DLL
    auto* base = reinterpret_cast<char*>(dll);
    auto* nt = reinterpret_cast<IMAGE_NT_HEADERS*>(base + reinterpret_cast<IMAGE_DOS_HEADER*>(base)->e_lfanew);
    auto* lib = reinterpret_cast<IMAGE_IMPORT_DESCRIPTOR*>(base + nt->OptionalHeader.DataDirectory[1].VirtualAddress);
    const FARPROC real = GetProcAddress(GetModuleHandleA(library), name);
    for (; lib->Name; lib++)
        for (auto* entry = reinterpret_cast<FARPROC*>(base + lib->FirstThunk); *entry; entry++) {
            if (*entry != real) continue;
            DWORD old;
            VirtualProtect(entry, 8, PAGE_READWRITE, &old);
            *entry = ours;
            return;
        }
    printf("the DLL does not import %s\n", name), exit(2);
}

// ---------------------------------------------------------------- key presses

struct Event { char bytes[0x30] = {}; };
static Object<0x10> g_eventClass;
static Event Key(UInt32 device, UInt32 key, float value, float held) {
    Event e;
    At<void*>(&e, 0) = g_eventClass, At<UInt32>(&e, 0x08) = device, At<UInt32>(&e, 0x20) = key, At<float>(&e, 0x28) = value, At<float>(&e, 0x2C) = held;
    return e;
}
static Event Mouse(UInt32 button, float value, float held) { return Key(1, button, value, held); }
static Event Keyboard(UInt32 key, float value, float held) { return Key(0, key, value, held); }

// One frame of 20 ms: hand the events to the DLL as the game would, return how many are left for the game. The DLL's
// own presses of the attack and shout controls are taken out of the count and noted: "Left+ Left Left-".
static std::string g_attacks;
static ULONGLONG g_frameTime = 20;
static bool g_tasksRun = true;  // false: the game doesn't get to its tasks and menus
static size_t Keys(std::vector<Event> events) {  // the key thread's part of the frame
    const Now now(Doing::Keys);
    void* head = nullptr;
    for (size_t i = events.size(); i-- > 0;) At<void*>(&events[i], 0x10) = head, head = &events[i];
    void* sink = g_sinks[0];
    const auto receive = reinterpret_cast<UInt32 (*)(void*, void**, void*)>((*static_cast<void***>(sink))[1]);
    g_clock += g_frameTime;
    CHECK(receive(sink, &head, g_dispatcher) == 0);
    size_t left = 0;
    for (void* e = head; e; e = At<void*>(e, 0x10)) {
        const char* control = At<const char*>(e, 0x18);
        if (!control) { left++; continue; }
        const std::string name = std::string(control).substr(0, std::string(control).find(' '));
        const float value = At<float>(e, 0x28), held = At<float>(e, 0x2C);
        CHECK(At<void*>(e, 0) == g_eventClass && At<UInt32>(e, 0x0C) == 0 && (value == 1 || value == 0));
        CHECK(name == "Shout" ? At<UInt32>(e, 0x20) == 0xFF
                              : At<UInt32>(e, 0x08) == 1 && At<UInt32>(e, 0x20) == (name == "Left" ? 0u : 1u));
        g_attacks += (g_attacks.empty() ? "" : " ") + name + (value == 0 ? "-" : held == 0 ? "+" : "");
    }
    return left;
}
static size_t Frame(std::vector<Event> events) {
    const size_t left = Keys(std::move(events));
    if (!g_tasksRun) return left;
    // the DLL's own thread asks for a UI task after each frame of keys: give it the time for that
    for (const ULONGLONG end = GetTickCount64() + 5000; !g_waiting && *reinterpret_cast<void**>(Address(kUiManager));) {
        if (GetTickCount64() > end) printf("FAILED: nobody asks for a UI task\n"), exit(1);
        YieldProcessor();
    }
    Menus();
    return left;
}
static size_t Press(Event (*device)(UInt32, float, float), UInt32 key, float seconds) {
    size_t left = Frame({device(key, 1, 0)});
    left += Frame({device(key, 1, seconds / 2)});
    left += Frame({device(key, 1, seconds)});
    return left + Frame({device(key, 0, seconds)});
}
static size_t Tap(Event (*device)(UInt32, float, float), UInt32 key) { return Press(device, key, 0.1f); }
// The attack buttons since the last time, once per change: "Left+ Left-"
static std::string Attacks() {
    std::string all;
    for (size_t at = 0; at < g_attacks.size();) {
        const size_t end = (std::min)(g_attacks.find(' ', at), g_attacks.size());
        const std::string word = g_attacks.substr(at, end - at);
        if (word.back() == '+' || word.back() == '-') all += (all.empty() ? "" : " ") + word;
        at = end + 1;
    }
    g_attacks.clear();
    return all;
}
static UInt32& State(void* caster) { return At<UInt32>(caster, 0x30); }
static void Frames(int count) { for (int i = 0; i < count; i++) CHECK(Frame({}) == 0); }
// Nobody presses a key in the very frame in which a menu opens or its cursor moves on, so a frame goes by.
static void Open(const char* menu, double highlighted) {
    g_menuNews = [=] { g_open = {menu}, g_highlighted = highlighted, g_contexts[1] = 3; };
    Frames(1);
}
static void Over(const char* menu) { g_menuNews = [=] { g_open.insert(menu); }, Frames(1); }
static void Highlight(double form) { g_highlighted = form, Frames(1); }
static void Point(double x, double y) { g_mouseX = x, g_mouseY = y, Frames(1); }
static void Close() { g_open.clear(), g_contexts[1] = 0; }
static std::string Said() { return g_said.empty() ? "" : g_said.back(); }

static HMODULE g_dll;
static LONG CALLBACK Crashed(EXCEPTION_POINTERS* e) {
    auto at = static_cast<char*>(e->ExceptionRecord->ExceptionAddress);
    if (e->ExceptionRecord->ExceptionCode == EXCEPTION_ACCESS_VIOLATION)
        printf("crash at DLL+%llx, game+%llx, reading %llx, after check %d\n", at - (char*)g_dll, at - g_base, e->ExceptionRecord->ExceptionInformation[1], g_checks.load());
    return EXCEPTION_CONTINUE_SEARCH;
}

int main(int, char** args) {
    AddVectoredExceptionHandler(1, Crashed);
    setvbuf(stdout, nullptr, _IONBF, 0);  // so that a crash still shows what failed before it
    BuildWorld();
    wchar_t here[MAX_PATH];
    GetCurrentDirectoryW(MAX_PATH, here);
    g_documents = here;
    for (const wchar_t* folder : {L"\\documents", L"\\My Games", L"\\Skyrim Special Edition", L"\\SKSE"})
        CreateDirectoryW((g_documents += folder).c_str(), nullptr);
    g_documents = std::wstring(here) + L"\\documents";
    DeleteFileW(SpotsFile().c_str());
    SKSEInterface skse = {};
    BuildSkse(skse);
    const auto start = [&](const char* file) {  // the game starts with this DLL
        const HMODULE dll = g_dll = LoadLibraryA(file);
        if (!dll) printf("can't load %s (error %lu)\n", file, GetLastError()), exit(2);
        Replace(dll, "shell32.dll", "SHGetKnownFolderPath", reinterpret_cast<FARPROC>(Documents));  // its log and the spots
        Replace(dll, "kernel32.dll", "GetTickCount64", reinterpret_cast<FARPROC>(Clock));
        CHECK(reinterpret_cast<_SKSEPlugin_Load>(GetProcAddress(dll, "SKSEPlugin_Load"))(&skse));
        CHECK(g_onMessage && g_onRevert && g_onSave && g_onLoad);
        SKSEMessagingInterface::Message loaded = {"SKSE", SKSEMessagingInterface::kMessage_DataLoaded, 0, nullptr};
        g_onMessage(&loaded);
    };
    start(args[1]);
    CHECK(At<UInt32>(g_dispatcher, 0x10) == 3 && g_sinks[1] == g_player && g_sinks[2] == g_view);  // first, order kept

    CHECK(Frame({}) == 0);
    CHECK(Tap(Keyboard, 3) == 4 && Tap(Mouse, 3) == 4);  // nothing on them yet: the game gets every event
    CHECK(Hud() == "" && g_hudMovie.clips.empty());      // and no window

    // put spells on keys: the list shows them at once
    g_rows = {{0x12FCD, "Flames"}, {0x7E8E4, "Blizzard"}, {0xCDB70, "Battle Cry"}, {0, "Magicka", false}, {double(0xFE013E07), "Unrelenting Force"}};
    Open("MagicMenu", 0x12FCD);
    CHECK(Tap(Mouse, 3) == 4 && g_rows[0].text == "Flames  [Mouse 4 right]" && g_redrawn == 1);
    CHECK(g_path == "_root.Menu_mc.inventoryLists.itemList.selectedEntry.formId");
    CHECK(g_listPath == "_root.Menu_mc.inventoryLists.itemList._entryList");
    Tap(Keyboard, 3), Tap(Keyboard, 3);
    CHECK(g_rows[0].text == "Flames  [2 left, Mouse 4 right]" && g_redrawn == 3);
    Highlight(0x7E8E4), Tap(Keyboard, 0x4E);
    CHECK(g_rows[1].text == "Blizzard  [Num +]");
    Highlight(0xCDB70), Tap(Keyboard, 0x4A);
    CHECK(g_rows[2].text == "Battle Cry  [Num -]");
    Highlight(0xFE013E07), Tap(Keyboard, 0x0B);  // a light plugin's id: the highest a menu can hand over
    CHECK(g_rows[4].text == "Unrelenting Force  [0]" && g_rows[3].text == "Magicka");
    CHECK(g_said.empty());
    const int drawn = g_redrawn;
    Frames(20);
    CHECK(g_redrawn == drawn);  // nothing new to show
    g_card = "Flames  [2 right]", Frames(6);  // the game copied the name from the list
    CHECK(g_card == "Flames" && g_redrawn == drawn);
    g_rows[0].text = "Flames", g_rows[1].text = "Blizzard";  // the game filled the list anew
    Frames(6);
    CHECK(g_redrawn == drawn + 1 && g_rows[0].text == "Flames  [2 left, Mouse 4 right]" && g_rows[1].text == "Blizzard  [Num +]");
    Highlight(0xABCDE), Tap(Keyboard, 0x0A);
    CHECK(Said() == "Only spells, powers and shouts can go on 9");
    Tap(Mouse, 4);
    CHECK(Said() == "Mouse 5 is already Sprint: change that in Settings > Controls first");
    At<UInt8>(g_input, 0x128) = 1, Highlight(0x12FCD);  // typing in the search box
    const size_t said = g_said.size();
    Tap(Keyboard, 0x0A);
    At<UInt8>(g_input, 0x128) = 0;
    Over("MessageBoxMenu"), Tap(Keyboard, 0x0A);
    CHECK(g_said.size() == said && g_equipped.empty());
    Open("FavoritesMenu", 0x12EB7), Tap(Keyboard, 0x0A);
    CHECK(g_path == "_root.MenuHolder.Menu_mc.itemList.selectedEntry.formId");
    CHECK(g_listPath == "_root.MenuHolder.Menu_mc.itemList._entryList");
    CHECK(Said() == "Only spells, powers and shouts can go on 9");
    Close();
    CHECK(Attacks() == "" && g_equipped.empty());

    // use them. The game answers through the caster's state: 1, 2, 4 charging, 3 ready, 6 flowing, 0 done
    using Equipped = std::vector<std::pair<UInt32, void*>>;
    const auto took = [](Equipped want) { const bool same = g_equipped == want; g_equipped.clear(); return same; };
    CHECK(Tap(Mouse, 3) == 0 && took({{0x12FCD, g_right}}));  // the game sees none of the hotkey itself
    State(g_rightCaster) = 1, Frames(1), State(g_rightCaster) = 4, Frames(25);
    CHECK(Attacks() == "Right+");  // the key is up, the attack button still down
    State(g_rightCaster) = 6, Frames(25);
    CHECK(Attacks() == "");
    Frames(10);
    CHECK(Attacks() == "Right-");
    State(g_rightCaster) = 0, Frames(50);
    CHECK(Tap(Mouse, 3) == 0 && took({}));  // it is still in that hand
    State(g_rightCaster) = 2, Frames(25), State(g_rightCaster) = 3, Frames(1);
    CHECK(Attacks() == "Right+ Right-");  // charged
    State(g_rightCaster) = 0;
    CHECK(Tap(Keyboard, 3) == 0 && took({{0x12FCD, g_left}}));
    State(g_leftCaster) = 3, Frames(1), State(g_leftCaster) = 0;
    CHECK(Attacks() == "Left+ Left-");
    CHECK(Tap(Keyboard, 0x4E) == 0 && took({{0x7E8E4, g_right}}));
    State(g_leftCaster) = 2, Frames(150), State(g_leftCaster) = 3, Frames(1), State(g_leftCaster) = 0;  // two-handed: the left caster
    CHECK(Attacks() == "Right+ Right-");
    CHECK(Tap(Keyboard, 0x4A) == 0 && took({{0xCDB70, g_voice}}));
    Frames(8);
    CHECK(Attacks() == "Shout+ Shout-");
    CHECK(Tap(Keyboard, 0x0B) == 0 && took({{0xFE013E07, nullptr}}));
    Frames(8);
    CHECK(Attacks() == "Shout+ Shout-");
    CHECK(Tap(Keyboard, 2) == 4 && took({}));  // 1 has no spell: still the game's favorites hotkey
    // ours first, in the middle and last among other events; mouse movement has no key
    Event move = Key(1, 0, 0, 0);
    At<UInt32>(&move, 0x0C) = 1, At<UInt32>(&move, 0x20) = 3;
    CHECK(Frame({Mouse(3, 1, 0), move, Keyboard(3, 1, 0), Keyboard(0x11, 1, 0), Keyboard(0x0B, 1, 0)}) == 2);
    Frame({Mouse(3, 0, 0.1f), Keyboard(3, 0, 0.1f), Keyboard(0x0B, 0, 0.1f)}), Frames(2);
    State(g_leftCaster) = State(g_rightCaster) = 3, Frames(8), State(g_leftCaster) = State(g_rightCaster) = 0;  // all at once
    CHECK(g_attacks.find("Right+") != std::string::npos && g_attacks.find("Left+") != std::string::npos && g_attacks.find("Shout-") != std::string::npos);
    Attacks(), g_equipped.clear();
    Frame({Mouse(3, 1, 0)}), Frames(3), State(g_rightCaster) = 2, Open("MagicMenu", 0), Frames(1);
    CHECK(Attacks() == "Right+ Right-");  // a menu opens in the middle of it
    Close(), State(g_rightCaster) = 0, Frame({Mouse(3, 0, 0.1f)}), Frames(200), g_equipped.clear();
    CHECK(Attacks() == "");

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
    CHECK(Attacks() == "");

    // save, start a new game, load with a changed load order
    g_onSave(&g_serialization);
    CHECK(g_record.size() == 5 * 12);
    g_onRevert(&g_serialization);
    CHECK(Tap(Mouse, 3) == 4 && took({}));
    static Object<0x100> movedShout;
    Form(movedShout, 0xFE022E07, 119, "Unrelenting Force", 0x28);
    g_onLoad(&g_serialization);
    At<void*>(g_process, 0xF0) = At<void*>(g_process, 0xF8) = nullptr;
    CHECK(Tap(Mouse, 3) == 0 && Tap(Keyboard, 3) == 0 && Tap(Keyboard, 0x0B) == 0);
    CHECK(took({{0x12FCD, g_right}, {0x12FCD, g_left}, {0xFE022E07, nullptr}}));  // each on its side again
    CHECK(Tap(Keyboard, 0x4A) == 4);  // its plugin is gone, so the key is free

    // the window while playing. 0,0 of the magic menu's cursor is outside every window
    Frames(200), Attacks(), g_equipped.clear();
    State(g_leftCaster) = State(g_rightCaster) = 0, At<void*>(g_process, 0xF0) = At<void*>(g_process, 0xF8) = nullptr;
    Frames(3);
    CHECK(Hud() == "2,left,Flames | 0,Unrelenting Force | Num +,both,Blizzard | Mouse 4,right,Flames");
    CHECK(g_hudMovie.elements.size() == 1 && g_hudMovie.elements[0] == "_root.HUDMovieBaseInstance.CoopSpellButtons");
    for (const char* mode : {"All", "StealthMode", "Swimming", "HorseMode"}) CHECK(g_hudMovie.clips[g_hudMovie.elements[0]].count(mode) == 1);
    for (const char* mode : {"CartMode", "InventoryMode", "DialogueMode"}) CHECK(g_hudMovie.clips[g_hudMovie.elements[0]].count(mode) == 0);
    // where it is on the stage: under the name of a place, wherever the screen's margins put that
    CHECK(Inside(HudWindow()) && Near(HudWindow().y, 15 + 35 + 5));
    // the log says once which area that was, and whether the game gave it
    const std::string known = "HUD Menu: visible area 0, 0 to 1280, 720 (from Flash), place names end at ";
    CHECK(Logged("HUD Menu: visible area") == 1 && Logged(known + "50 (from Flash)\n") == 1);
    CHECK(Logged("MagicMenu: visible area 0, 0 to 1280, 720 (from Flash)\n") == 1);
    g_placeName = 48.2, Frames(100);
    CHECK(Inside(HudWindow()) && Near(HudWindow().y, 48.2 + 35 + 5));
    CHECK(Logged("HUD Menu: visible area") == 2 && Logged(known + "83.2 (from Flash)\n") == 1);
    g_stageKnown = false, Frames(100);  // no answer from Flash: a 16:9 screen
    CHECK(Inside(HudWindow()));
    CHECK(Logged("HUD Menu: visible area") == 3 && Logged("HUD Menu: visible area 0, 0 to 1280, 720 (DEFAULT, no answer from Flash), place") == 1);
    g_stageKnown = true, g_placeName = 15, Frames(4);
    int painted = g_hudMovie.drawn;
    Frames(100);
    CHECK(g_hudMovie.drawn == painted);  // nothing new: nothing drawn
    Tap(Mouse, 3), Frames(2);
    CHECK(Hud() == "2,left,Flames | 0,Unrelenting Force | Num +,both,Blizzard | Mouse 4,right,Flames!");  // casting
    CHECK(g_hudMovie.drawn - painted < 4);  // only that part
    State(g_rightCaster) = 3, Frames(4), State(g_rightCaster) = 0, Frames(4);
    CHECK(Hud().find('!') == std::string::npos);
    Attacks(), g_equipped.clear();
    g_contexts[1] = 1, Frames(4);  // dialogue
    CHECK(Hud() == "");
    g_contexts[1] = 0, Frames(4);
    CHECK(Hud().size() > 50);
    g_menuNews = [] { g_open = {"Loading Menu"}; }, Frames(1);
    const int asked = g_asked;
    Frames(100), Close();
    CHECK(g_asked == asked);  // during a loading screen the player may not be there yet
    Frames(4);
    CHECK(g_asked > asked);
    g_hudMovie = Movie(), g_hudReady = false, Frames(10);  // a HUD that doesn't say yet where it is
    CHECK(g_hudMovie.clips.empty() && g_hudMovie.elements.empty() && Logged("place names end at 83 (DEFAULT, no answer from Flash)\n") == 1);
    g_hudReady = true, Frames(4);
    CHECK(Hud().size() > 50 && g_hudMovie.elements.size() == 1 && Inside(HudWindow()));
    g_hudMovie = Movie(), g_hudMode = "CartMode", Frames(4);  // the game made a new HUD, and you are in a cart
    CHECK(g_hudMovie.elements.size() == 1 && Hud() == "" && g_hudMovie.clips[g_hudMovie.elements[0]]["_visible"] == "false");
    g_hudMovie = Movie(), g_hudMode = "All", Frames(4);
    CHECK(Hud().size() > 50);

    // Home is the game's wherever nothing is being arranged: while playing, in dialogue, with the console or a message open
    CHECK(Tap(Keyboard, 0xC7) == 4);
    g_contexts[1] = 1;
    CHECK(Tap(Keyboard, 0xC7) == 4);
    for (const char* other : {"Console", "MessageBoxMenu"}) {
        Open("MagicMenu", 0x12FCD), Over(other);
        CHECK(Tap(Keyboard, 0xC7) == 4 && InMenu().find("Which button is where?") == std::string::npos);
    }
    Open("MagicMenu", 0x12FCD), At<UInt8>(g_input, 0x128) = 1;  // typing in the search box
    CHECK(Tap(Keyboard, 0xC7) == 4);
    At<UInt8>(g_input, 0x128) = 0, Close(), Frames(4);
    CHECK(Hud().size() > 50 && Attacks() == "" && Spots() == "no file");

    // arranging, in the magic menu
    const std::string hint = "Home or click: arrange buttons";
    Open("MagicMenu", 0x12FCD), Frames(4);
    CHECK(Hud() == "" && InMenu() == "2,left,Flames | 0,Unrelenting Force | Num +,both,Blizzard | Mouse 4,right,Flames | " + hint);
    CHECK(Tap(Mouse, 0) == 4 && InMenu().find(hint) != std::string::npos);  // a click somewhere else is the menu's
    CHECK(Tap(Keyboard, 0xC7) == 0 && InMenu().find("Which button is where?") == 0);
    CHECK(InMenu().find("No spot yet: 2, 0, Num +, Mouse 4") != std::string::npos);
    CHECK(Spots() == "no file");
    g_onSave(&g_serialization);
    const auto saved = g_record;
    CHECK(Tap(Keyboard, 0x4E) == 0 && Tap(Mouse, 3) == 0 && Tap(Mouse, 4) == 0 && Tap(Keyboard, 3) == 0);
    CHECK(Spots() == "columns = 3\nspots = Num +, Mouse 4, Mouse 5, 2\n");
    CHECK(InMenu().find(" | Num +,both,Blizzard | Mouse 4,right,Flames | Mouse 5 | 2,left,Flames") != std::string::npos);
    CHECK(Tap(Keyboard, 0xC9) == 0 && Spots() == "columns = 4\nspots = Num +, Mouse 4, Mouse 5, 2\n");
    CHECK(Tap(Keyboard, 0x11) == 0 && Tap(Mouse, 1) == 0 && Tap(Mouse, 8) == 0);  // W, right button, wheel: nothing reaches the menu
    // a click on the second spot: four columns of 82, 24 + 52 from the top
    Point(1280 - 84 - 200, 90);
    CHECK(Tap(Mouse, 0) == 0 && Tap(Keyboard, 0xD3) == 0 && Spots() == "columns = 4\nspots = Num +, , Mouse 5, 2\n");
    Event move2 = Key(1, 0, 0, 0);
    At<UInt32>(&move2, 0x0C) = 1;
    CHECK(Frame({move2}) == 1);  // the cursor still moves
    CHECK(Frame({Keyboard(0x01, 1, 0)}) == 0 && InMenu().find(hint) != std::string::npos);  // Esc: done, and the menu stays open
    CHECK(Frame({Keyboard(0x01, 1, 0.02f)}) == 0 && Frame({Keyboard(0x01, 0, 0.04f)}) == 0);
    CHECK(Tap(Keyboard, 0x01) == 4);  // the next Esc is the menu's
    CHECK(InMenu() == "Num +,both,Blizzard | Mouse 5 | 2,left,Flames | 0,Unrelenting Force | Mouse 4,right,Flames | " + hint);
    CHECK(Tap(Mouse, 0) == 0 && InMenu().find("Which button is where?") == 0);  // a click on the window arranges too
    Frame({Mouse(3, 1, 0)}), Close();  // the menu goes away with a button down
    g_equipped.clear();
    CHECK(Frame({Mouse(3, 1, 0.1f)}) == 0 && Frame({Mouse(3, 0, 0.2f)}) == 0);
    Frames(20);
    CHECK(Attacks() == "" && took({}));  // arranging never casts
    CHECK(Spots() == "columns = 4\nspots = Num +, Mouse 4, Mouse 5, 2\n");
    g_onSave(&g_serialization);
    CHECK(g_record == saved);  // and never changes which spell is on which button
    CHECK(Hud() == "Num +,both,Blizzard | Mouse 4,right,Flames | Mouse 5 | 2,left,Flames | 0,Unrelenting Force");
    At<void*>(g_process, 0xF8) = nullptr;
    CHECK(Tap(Mouse, 3) == 0 && took({{0x12FCD, g_right}}));  // and the button works as before
    g_onRevert(&g_serialization), Frames(4);
    CHECK(Hud() == "");  // another character without spells on buttons
    g_menuMovie = Movie(), Open("MagicMenu", 0x12FCD), Frames(4);
    CHECK(InMenu() == hint);
    Close();

    // every number of columns, on a 16:9 and on a 21:9 screen: all of the window is visible, playing and in the menu
    g_recordRead = false, g_onLoad(&g_serialization), Frames(4);
    for (const Area& visible : {Area{0, 0, 1280, 720}, Area{-220, 0, 1720, 720}}) {
        g_visible = visible;
        Open("MagicMenu", 0x12FCD), Frames(4), Tap(Keyboard, 0xC7);
        for (int i = 0; i < 6; i++) Tap(Keyboard, 0xC9), Tap(Keyboard, 0xC9);
        for (int columns = 6; columns >= 1; columns--) {
            const std::string now = "columns = " + std::to_string(columns) + "\n";
            for (int i = 0; i < 6 && Spots().find(now) != 0; i++) Tap(Keyboard, 0xD1);
            CHECK(Spots().find(now) == 0);
            const Area arranging = MenuWindow();
            CHECK(arranging.x >= visible.x && arranging.x + arranging.w <= visible.x + visible.w - 60 && arranging.y >= 0 && arranging.y + arranging.h <= 720);
            Tap(Keyboard, 0xC7), Frames(4);
            CHECK(InMenu().find(hint) != std::string::npos && Inside(MenuWindow()) && Near(MenuWindow().y, 24));
            Close(), Frames(4);
            CHECK(Hud().size() > 50 && Inside(HudWindow()) && Near(HudWindow().y, 55));
            Open("MagicMenu", 0x12FCD), Frames(4), Tap(Keyboard, 0xC7);
        }
        for (int i = 0; i < 6 && Spots().find("columns = 4") != 0; i++) Tap(Keyboard, 0xC9);
        Tap(Keyboard, 0xC7), Close(), Frames(4);
    }
    g_visible = {0, 0, 1280, 720};

    // a spell on each of the 34 buttons there are, in an arrangement much too tall for the screen: one button in the
    // first spot, one in the twelfth row, the rest without a spot. The window is drawn smaller, and clicks still find it.
    const auto five = g_record;
    g_record.clear();
    for (UInt32 key = 2; key < 0x108; key++) {
        const bool usable = key <= 0x0D || (key >= 0x47 && key <= 0x53) || (key >= 0x64 && key <= 0x66) || key == 0xB5 || key >= 0x103;
        const UInt32 item[3] = {key, 0x12FCD, 0};
        if (usable) g_record.insert(g_record.end(), (const char*)item, (const char*)item + sizeof(item));
    }
    CHECK(g_record.size() == 34 * 12);
    g_recordRead = false, g_onLoad(&g_serialization), Open("MagicMenu", 0x12FCD), Frames(4), Tap(Keyboard, 0xC7);
    for (int i = 0; i < 6; i++) Tap(Keyboard, 0xC9);
    Point(MenuWindow().x + 60, MenuWindow().y + 80), Tap(Mouse, 0);
    for (int i = 0; i < 40; i++) Tap(Keyboard, 0xD3), Tap(Keyboard, 0xCD);  // empty every spot
    CHECK(Spots() == "columns = 6\nspots = \n");
    for (int i = 0; i < 6; i++) Tap(Keyboard, 0xD1);
    for (int i = 0; i < 40; i++) Tap(Keyboard, 0xCB);
    Tap(Mouse, 3);
    for (int i = 0; i < 40; i++) Tap(Keyboard, 0xD0);
    Tap(Keyboard, 3);
    CHECK(Spots() == "columns = 1\nspots = Mouse 4, , , , , , , , , , , 2\n");
    Tap(Keyboard, 0xC7), Frames(4);
    Area tall = MenuWindow();
    CHECK(Inside(tall) && tall.y + tall.h <= 630.01 && atof(g_menuMovie.clips["_root.CoopSpellButtons.window"]["_xscale"].c_str()) < 80);
    Point(tall.x + 60, tall.y + tall.h + 5);  // under the smaller window, where the full size would reach
    CHECK(Tap(Mouse, 0) == 4 && InMenu().find("Which button is where?") == std::string::npos);
    Point(tall.x + 3, tall.y + tall.h - 3);
    CHECK(Tap(Mouse, 0) == 0 && InMenu().find("Which button is where?") == 0);
    Close(), Frames(4);
    tall = HudWindow();
    CHECK(Inside(tall) && Near(tall.y, 55) && tall.y + tall.h <= 630.01 && tall.h > 500);
    // back to five buttons in four columns; the window has its full size again
    Open("MagicMenu", 0x12FCD), Frames(4), Tap(Keyboard, 0xC7);
    for (int i = 0; i < 40; i++) Tap(Keyboard, 0xD3), Tap(Keyboard, 0xD0);
    for (int i = 0; i < 3; i++) Tap(Keyboard, 0xC9);
    for (int i = 0; i < 40; i++) Tap(Keyboard, 0xCB);
    for (int i = 0; i < 40; i++) Tap(Keyboard, 0xD3), Tap(Keyboard, 0xCD);
    for (int i = 0; i < 40; i++) Tap(Keyboard, 0xCB);
    Tap(Keyboard, 0x4E), Tap(Mouse, 3), Tap(Mouse, 4), Tap(Keyboard, 3);
    CHECK(Spots() == "columns = 4\nspots = Num +, Mouse 4, Mouse 5, 2\n");
    g_record = five, g_onRevert(&g_serialization), g_recordRead = false, g_onLoad(&g_serialization), Close(), Frames(4);
    CHECK(Inside(HudWindow()) && g_hudMovie.clips["_root.HUDMovieBaseInstance.CoopSpellButtons.window"]["_xscale"] == "100");

    // a spell name with letters that mean something in the window's text
    static Object<0x100> odd;
    Spell(odd, 0x12FCD, "Fire & <Ice>", g_right, 0), Frames(4);
    CHECK(Hud().find("Fire &amp; &lt;Ice&gt;") != std::string::npos && Hud().find("<Ice>") == std::string::npos);
    Spell(g_flames, 0x12FCD, "Flames", g_right, 0), g_onRevert(&g_serialization), Frames(4);

    // ---- two threads
    // The key thread is held up for as long as a UI task runs? Then a UI task that needs something of the key thread
    // stops the game for good. So a whole frame of keys, a save and a load must get through in the middle of each of them.
    g_hudMovie = g_menuMovie = Movie();
    g_recordRead = false, g_onLoad(&g_serialization), Frames(4);
    int through = 0;
    for (int round = 0; round < 60; round++) {
        if (round == 20) Open("MagicMenu", 0x12FCD);
        if (round == 40) Open("FavoritesMenu", 0x12EB7);
        if (round % 10 == 0) g_hudMovie = g_menuMovie = Movie(), g_rows[0].text = "Flames";  // Invoke, not only GetVariable
        const auto interrupt = [&] {
            auto done = std::async(std::launch::async, [&] {
                Keys({Keyboard(3, 1, 0)}), Keys({Keyboard(3, 0, 0.02f)});
                g_onSave(&g_serialization), g_onRevert(&g_serialization), g_recordRead = false, g_onLoad(&g_serialization);
            });
            if (done.wait_for(std::chrono::seconds(10)) != std::future_status::ready)
                printf("FAILED: the key thread and a UI task wait for each other\n"), fflush(stdout), _exit(1);
            ++through;
        };
        if (round % 4 == 3) g_whileAsking.Set(interrupt, 0);
        else g_meanwhile.Set(interrupt, round * 5 % 23);
        Frames(8);
    }
    CHECK(through == 60);
    Close(), Frames(200), Attacks(), g_equipped.clear();

    // the game doesn't get to its tasks for a while: the buttons work, nothing piles up, and nobody asks the player much
    g_record = five, g_recordRead = false, g_onLoad(&g_serialization), Frames(4);
    CHECK(Hud().size() > 50);
    At<void*>(g_process, 0xF8) = nullptr, g_tasksRun = false;
    CHECK(Tap(Mouse, 3) == 0 && took({{0x12FCD, g_right}}));
    State(g_rightCaster) = 3, Frames(4), State(g_rightCaster) = 0;
    CHECK(Attacks() == "Right+ Right-");
    int before = g_asked;
    painted = g_hudMovie.drawn, Frames(500);
    CHECK(g_asked == before && g_waiting == 1 && g_hudMovie.drawn == painted);
    g_hudMovie = Movie(), g_onRevert(&g_serialization), Menus();
    CHECK(Hud() == "");  // a save was loaded meanwhile: the old character's spells are not drawn any more
    g_recordRead = false, g_onLoad(&g_serialization), g_tasksRun = true, Frames(4);
    CHECK(Hud().size() > 50);

    // a loading screen may have come up unseen: the player is asked for one frame more at most
    g_tasksRun = false, Frames(1), before = g_asked, Frames(20);
    CHECK(g_asked == before);
    g_tasksRun = true, Frames(4);

    // SKSE has nobody to give a UI task to
    Sleep(50), Menus();  // no task on its way any more
    Pointer(kUiManager, nullptr), g_hudMovie = Movie(), Frames(100);
    CHECK(Hud() == "" && g_waiting == 0);
    Pointer(kUiManager, g_uiManager), Frames(5);
    CHECK(Hud().size() > 50);

    // a menu that is gone never gives a key its spell, whether its end was seen or the menus just stopped
    const auto keys = [] { g_onSave(&g_serialization); return g_record; };
    const auto bound = keys();
    const size_t told = g_said.size();
    Open("MagicMenu", 0x12FCD), Open("InventoryMenu", 0xCDB70);
    Tap(Keyboard, 0x52), Tap(Keyboard, 0xC7);
    CHECK(keys() == bound && InMenu().find("Which button is where?") == std::string::npos);
    Open("MagicMenu", 0x12FCD), g_tasksRun = false, g_open = {"InventoryMenu"}, Frames(6);
    CHECK(Tap(Keyboard, 0x52) == 4 && Tap(Keyboard, 0xC7) == 4 && keys() == bound);
    g_tasksRun = true, Open("MagicMenu", 0x7E8E4);
    Tap(Keyboard, 0x52);
    CHECK(keys().size() == bound.size() + 12);
    CHECK(Hud() == "" && InMenu().find("Num 0,both,Blizzard") != std::string::npos);  // the one that is highlighted now
    Tap(Keyboard, 0x52);
    CHECK(keys() == bound && g_said.size() == told);
    Tap(Keyboard, 0xC7), g_tasksRun = false, Frames(3), g_tasksRun = true, Frames(4);  // but a short stop ends nothing
    CHECK(InMenu().find("Which button is where?") == 0 && Tap(Keyboard, 0xC7) == 0);
    g_tasksRun = false, Frames(2), Keys({Keyboard(0x52, 1, 0)}), Keys({Keyboard(0x52, 0, 0.02f)}), g_tasksRun = true, Frames(4);
    CHECK(keys().size() == bound.size() + 12);
    Tap(Keyboard, 0x52);
    CHECK(keys() == bound);
    for (const auto& [time, frames] : {std::pair<ULONGLONG, int>{300, 1}, {1, 30}}) {  // one slow frame, many quick ones
        g_tasksRun = false, g_frameTime = time, Frames(frames);
        Keys({Keyboard(0x52, 1, 0)}), Keys({Keyboard(0x52, 0, 0.02f)});
        g_tasksRun = true, g_frameTime = 20, Frames(4);
        CHECK(keys().size() == bound.size() + 12);
        Tap(Keyboard, 0x52);
        CHECK(keys() == bound);
    }
    Close(), Frames(4);

    // the UI tasks come only with every second frame of keys: the window still keeps up
    const auto halves = [](int count) {
        for (int i = 0; i < count; i++) Keys({}), Frame({});
    };
    At<void*>(g_process, 0xF8) = nullptr, Keys({Mouse(3, 1, 0)}), Frame({Mouse(3, 0, 0.02f)}), halves(2);
    CHECK(Hud().find("Mouse 4,right,Flames!") != std::string::npos);
    State(g_rightCaster) = 3, halves(5), State(g_rightCaster) = 0, halves(5);
    CHECK(Hud().size() > 50 && Hud().find('!') == std::string::npos);
    Attacks(), g_equipped.clear();

    // now both at once: keys on one thread, tasks and menus on another, saves on a third. Outside the magic menu a
    // spell is "highlighted" that must never get a key.
    g_onRevert(&g_serialization), Frames(4), g_record.clear(), g_said.clear();
    CopyFileW(SpotsFile().c_str(), L"spots.ini", FALSE);
    std::atomic<bool> over{false};
    std::atomic<int> frames{0}, saves{0};
    const int looks = g_looks, drawnBefore = g_drawnInAll;
    std::thread keyThread([&] {
        std::mt19937 dice(1);
        const auto frame = [&](std::vector<Event> events) {
            Keys(std::move(events)), ++frames;
            for (UInt32 wait = dice() % 20000; wait > 0; wait--) YieldProcessor();  // so that they meet at every point
        };
        const UInt32 some[] = {2, 3, 0x0B, 0x0C, 0x4A, 0x4E, 0x52, 0xC7, 0xD0, 0xD3, 0x01};
        while (!over) {
            const bool mouse = dice() % 3 == 0;
            const UInt32 key = mouse ? dice() % 5 : some[dice() % 11];
            const auto device = mouse ? Mouse : Keyboard;
            frame({device(key, 1, 0)}), frame({}), frame({device(key, 1, 0.04f)}), frame({device(key, 0, 0.06f)});
            State(g_rightCaster) = dice() % 4, State(g_leftCaster) = dice() % 4;
            g_attacks.clear(), g_equipped.clear(), g_said.clear();
        }
    });
    std::thread saveThread([&] {
        for (; !over; Sleep(1)) {
            g_onSave(&g_serialization), ++saves;
            if (saves % 10 == 0) g_onRevert(&g_serialization), g_recordRead = false, g_onLoad(&g_serialization);
        }
    });
    {
        std::mt19937 dice(2);
        const ULONGLONG end = GetTickCount64() + 3000;
        int pause = g_looks + 200;
        for (int i = 0; GetTickCount64() < end; i++) {
            if (i % 40 == 0) {
                const int next = i / 40 % 4;
                g_menuNews = [=] {
                    if (next != 1) g_contexts[1] = next ? 3 : 0;
                    g_open = next == 0 ? std::set<std::string>{} : std::set<std::string>{next == 3 ? "Loading Menu" : next == 2 ? "InventoryMenu" : "MagicMenu"};
                    g_highlighted = next == 1 ? 0x12FCD : 0xCDB70;
                    if (next == 1) g_menuMovie = Movie(), g_contexts[1] = 3;
                    if (next == 3) g_hudMovie = Movie();
                };
            }
            Menus();
            g_mouseX = 900 + dice() % 380, g_mouseY = dice() % 700, g_rows[0].text = "Flames";  // the game works on its menus itself
            if (dice() % 4 == 0) std::this_thread::yield();
            if (g_looks >= pause) Sleep(8), pause = g_looks + 200;  // no UI tasks for a while
        }
        over = true;
    }
    keyThread.join(), saveThread.join();
    printf("  two threads: %d frames of keys, %d UI tasks, %d saves, %d drawings\n", frames.load(), g_looks - looks, saves.load(),
           g_drawnInAll - drawnBefore);
    CHECK(frames > 1000 && g_looks - looks > 1000 && saves > 100 && g_drawnInAll - drawnBefore > 300);
    State(g_rightCaster) = State(g_leftCaster) = 0, g_menuNews = nullptr, Close(), Frames(300), Attacks(), g_equipped.clear();
    const auto after = keys();
    CHECK(after.size() >= 12);
    for (size_t at = 0; at + 12 <= after.size(); at += 12) CHECK(At<UInt32>((void*)&after[at], 4) == 0x12FCD);
    CHECK((Hud() == "") == after.empty());
    // the log says which thread does what, once each
    for (const char* what : {" brings the keys\n", " works on the menus\n"}) CHECK(Logged(what) >= 1);
    CHECK(Logged("keys come while the menus are being worked on\n") == 1);
    CopyFileW(L"spots.ini", SpotsFile().c_str(), FALSE);  // the random keys arranged the buttons as well

    // the game starts again: another copy of the DLL, which knows nothing but the file
    CopyFileA(args[1], "again.dll", FALSE);
    g_hudMovie = Movie(), start("again.dll");
    g_record = five, g_recordRead = false, g_onLoad(&g_serialization), Frames(4);
    CHECK(Hud() == "Num +,both,Blizzard | Mouse 4,right,Flames | Mouse 5 | 2,left,Flames | 0,Unrelenting Force");

    printf("  %s in a pretend game: %d checks, %d failed\n", "SpellHotkeys.dll", g_checks.load(), g_failed.load());
    return g_failed != 0;
}
