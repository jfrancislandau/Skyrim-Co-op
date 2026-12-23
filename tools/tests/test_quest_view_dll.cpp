// Loads the finished CoopQuestView.dll into a pretend Skyrim with a journal, lets seconds pass, and looks at what it
// sends and writes. quest_view.py builds and runs it on every build: test_dll.exe <dll>
//
// As in test_spell_hotkeys_dll.cpp, a large empty block stands where the game's code and data would be, with pretend
// functions and objects at the game's own addresses. The offsets are written out by hand, not taken from the DLL.
//
// This program's main thread is the game's: it owns the window and takes its messages between two frames. Input comes on
// a worker thread, as in the real game, where scripts change the journal at the same time. So the journal's memory can
// only be reached, and the game's functions only be called, while the main thread takes its messages.
#include "skse64/PluginAPI.h"

#include <cstdio>
#include <functional>
#include <map>
#include <set>
#include <string>
#include <thread>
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

static char g_world[0x3700000];  // the pretend game's code and data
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

// ---------------------------------------------------------------- the pretend game

static Object<0x140> g_dispatcher;
static Object<0x200> g_menus;
static Object<0x1000> g_player;
static void* g_sinks[4];
static std::set<std::string> g_strings, g_open;
static ULONGLONG g_clock = 1000000;
static int g_texts = 0;  // the game's strings the DLL holds and must give back
static const DWORD g_mainThread = GetCurrentThreadId();
static bool g_between = false;  // the main thread is between two frames

static void Allowed(const char* what) {
    if (g_between && GetCurrentThreadId() == g_mainThread) return;
    printf("FAILED: %s %s\n", what, GetCurrentThreadId() == g_mainThread ? "in the middle of a frame" : "from another thread than the main one");
    ExitProcess(1);
}
static void Unlocked();  // a message from another player can arrive now

static const char* Text(const char* s) { return g_strings.insert(s).first->c_str(); }
static void** StringCtor(void** self, const char* s) { *self = const_cast<char*>(Text(s)); return self; }
static void StringRelease(void**) {}
static void Crc(UInt32* out, UInt64) { *out = 0; }
static void AddSink(void* dispatcher, void* sink) { g_sinks[At<UInt32>(dispatcher, 0x10)++] = sink; }
static bool IsMenuOpen(void*, const char** name) { Allowed("IsMenuOpen was called"), Unlocked(); return g_open.count(*name) != 0; }
static ULONGLONG WINAPI Clock() { return g_clock; }

static void Set(void* string, const std::string& text) {  // BSString: text, length, room
    if (At<char*>(string, 0)) free(At<char*>(string, 0)), --g_texts;
    At<char*>(string, 0) = _strdup(text.c_str()), ++g_texts;
    At<UInt16>(string, 8) = At<UInt16>(string, 10) = UInt16(text.size() + 1);
}
static bool SetString(void* string, const char* text, UInt32) { Set(string, text); return true; }
static void Free(void* heap, void* text, bool) { CHECK(heap == g_base + 0x035F11E0); free(text), --g_texts; }

struct Shown { void* objective; UInt32 instance, state; };
static std::vector<Shown> g_shown;
static std::string FillIn(std::string text, UInt32 instance) {
    const size_t at = text.find("<Alias=Fort>");
    return at == std::string::npos ? text : text.replace(at, 12, instance == 5 ? "Fort Greymoor" : "?");
}
static void ObjectiveText(Shown* shown, void* out) {
    Allowed("an objective's text was asked for"), Unlocked();
    Set(out, FillIn(At<const char*>(shown->objective, 0), shown->instance));
}
static void FillInTags(void* string, void* quest, UInt32 instance) {
    Allowed("a quest's name was asked for"), Unlocked();
    CHECK(quest != nullptr);
    Set(string, FillIn(At<char*>(string, 0), instance));
}

struct Quest {
    Object<0x268> form;
    Quest(const char* name, UInt8 type, UInt16 flags = 1, bool stages = true) {
        At<const char*>(form, 0x30) = name ? Text(name) : nullptr;
        At<UInt16>(form, 0xDC) = flags, At<UInt8>(form, 0xDF) = type;
        if (stages) At<void*>(form, 0xF0) = g_world;
    }
};
static void Show(Quest& quest, const char* text, UInt32 state = 1, UInt32 instance = 0) {
    char* objective = static_cast<char*>(calloc(1, 0x28));
    At<const char*>(objective, 0) = Text(text), At<void*>(objective, 0x08) = quest.form;
    g_shown.push_back({objective, instance, state});
}

// The journal's list lives in one of two places, closed to everybody but the main thread between two frames. It moves
// each time, as it does when a script adds an objective.
static void Between(const std::function<void()>& work) {
    static char* const places = static_cast<char*>(VirtualAlloc(nullptr, 0x2000, MEM_RESERVE | MEM_COMMIT, PAGE_NOACCESS));
    static int turn = 0;
    char* const place = places + 0x1000 * (turn++ % 2);
    DWORD old;
    VirtualProtect(place, 0x1000, PAGE_READWRITE, &old);
    if (g_shown.size() * sizeof(Shown) > 0x1000) printf("too many objectives for this test\n"), exit(2);
    if (!g_shown.empty()) memcpy(place, g_shown.data(), g_shown.size() * sizeof(Shown));
    At<void*>(g_player, 0x588) = place, At<UInt32>(g_player, 0x590) = At<UInt32>(g_player, 0x598) = UInt32(g_shown.size());
    g_between = true, work(), g_between = false;
    VirtualProtect(place, 0x1000, PAGE_NOACCESS, &old);
}
static LONG CALLBACK OnCrash(EXCEPTION_POINTERS* e) {
    if (e->ExceptionRecord->ExceptionCode != EXCEPTION_ACCESS_VIOLATION) return EXCEPTION_CONTINUE_SEARCH;
    printf("FAILED: memory was read that is closed now (%s)\n", GetCurrentThreadId() == g_mainThread ? "main thread" : "another thread: is the journal read there?");
    ExitProcess(1);
}

static void BuildWorld() {
    DWORD old;
    VirtualProtect(g_world, sizeof(g_world), PAGE_EXECUTE_READWRITE, &old);
    Pointer(0x0315CEA0, g_dispatcher), Pointer(0x020F6A00, g_menus);
    Function(0x00CEC5D0, StringCtor), Function(0x00CED9A0, StringRelease), Function(0x00CC8460, Crc);
    Function(0x005DC8C0, AddSink), Function(0x00FA37B0, IsMenuOpen);
    Function(0x0010AC10, SetString), Function(0x00CC4510, Free);
    Function(0x0038AB30, ObjectiveText), Function(0x00392B80, FillInTags);
    At<void*>(g_dispatcher, 0) = g_sinks, At<UInt32>(g_dispatcher, 8) = 4;
}

// ---------------------------------------------------------------- pretend SKSE and messaging mod

struct Sender { UInt64 connection; const char* name; bool isHost; };
struct Received { const char* channel; const void* data; size_t size; Sender sender; UInt32 flags; UInt64 sequence; };
struct Target { UInt32 kind; UInt64 connection; const char* name; };
static SKSEMessagingInterface g_messaging;
static SKSEMessagingInterface::EventCallback g_onMessage;
static void (*g_receive)(const Received*, void*);
static std::vector<std::string> g_sent;
static UInt32 g_flags = 0, g_result = 0;
static bool g_connected = false, g_installed = true;

static UInt32 Register(const char* channel, void (*callback)(const Received*, void*), void*, UInt64*) {
    CHECK(!strcmp(channel, "coop.quest-view.v1"));
    g_receive = callback;
    return 0;
}
static UInt32 Send(const char* channel, Target target, const void* data, size_t size, UInt32 flags) {
    Unlocked();
    CHECK(!strcmp(channel, "coop.quest-view.v1") && target.kind == 4 && size <= 24 * 1024);
    g_flags = flags;
    if (g_result) return g_result;
    g_sent.emplace_back(static_cast<const char*>(data), size);
    if (flags & 4) {  // our own message comes back at once, from inside the call
        const Received back = {channel, data, size, {1, "Me", false}, flags, 0};
        g_receive(&back, nullptr);
    }
    return 0;
}
static struct { UInt32 version; void* calls[6]; } g_interface = {2, {(void*)Register, nullptr, (void*)Send}};
static UInt32 Query(UInt32 version, void** out) { *out = &g_interface; return version == 2 ? 0 : 2; }
static int g_turns = 0;
static bool IsConnected() { ++g_turns, Unlocked(); return g_connected; }
static void Unlocked() {  // else this waits for ever, or ends the program
    const Received nonsense = {"coop.quest-view.v1", "?", 1, {99, "Nobody", false}, 3, 1};
    if (g_receive) g_receive(&nonsense, nullptr);
}

static void* QueryInterface(UInt32 id) { return id == kInterface_Messaging ? &g_messaging : nullptr; }
static HMODULE WINAPI Module(const wchar_t* name) {
    const std::wstring s = name ? name : L"";
    return !g_installed ? nullptr : s == L"STRPluginMessagingAPI.dll" ? HMODULE(1) : s == L"STRPluginMessagingBridge.dll" ? HMODULE(2)
                                                                                                : GetModuleHandleA(nullptr);
}
static FARPROC WINAPI Export(HMODULE module, const char* name) {
    if (module == HMODULE(1) && !strcmp(name, "STR_QueryPluginMessagingInterface")) return FARPROC(Query);
    if (module == HMODULE(2) && !strcmp(name, "STRPM_IsSTRSessionConnected")) return FARPROC(IsConnected);
    return nullptr;
}
static HRESULT WINAPI NoDocuments(const GUID&, DWORD, HANDLE, PWSTR* path) { *path = nullptr; return E_FAIL; }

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

// ---------------------------------------------------------------- the test

static const char kFile[] = "Data\\SkyrimTogetherReborn\\logs\\coop-quest-data.js";
static std::string File() {
    std::string content;
    if (FILE* file = fopen(kFile, "rb")) {
        char part[4096];
        for (size_t n; (n = fread(part, 1, sizeof(part), file)) > 0;) content.append(part, n);
        fclose(file);
    }
    return content;
}

// The thread of the DLL that asks for turns: it waits here until the test lets it make another round.
struct Asker {
    HANDLE go = CreateEventA(nullptr, FALSE, FALSE, nullptr), waits = CreateEventA(nullptr, FALSE, FALSE, nullptr);
};
static Asker* g_asker = nullptr;
static HANDLE g_newAsker = CreateEventA(nullptr, FALSE, FALSE, nullptr);
static void WINAPI Pause(DWORD ms) {
    static thread_local Asker* me = nullptr;
    CHECK(ms == 1000);
    if (!me) g_asker = me = new Asker, SetEvent(g_newAsker);
    else SetEvent(me->waits);
    WaitForSingleObject(me->go, INFINITE);
}
static void Await(HANDLE event) {
    if (WaitForSingleObject(event, 20000) != WAIT_OBJECT_0) printf("FAILED: the DLL's own thread doesn't come back\n"), ExitProcess(1);
}
static void Asks() { SetEvent(g_asker->go), Await(g_asker->waits); }

static LRESULT CALLBACK OnWindow(HWND window, UINT message, WPARAM w, LPARAM l) {
    CHECK(message < 0xC000);  // the DLL's own message is none of the game's business
    return DefWindowProcW(window, message, w, l);
}
static HWND MakeWindow() {
    WNDCLASSW kind = {};
    kind.lpfnWndProc = OnWindow, kind.lpszClassName = L"Skyrim Special Edition";
    RegisterClassW(&kind);
    return CreateWindowExW(0, kind.lpszClassName, L"", 0, 0, 0, 0, 0, nullptr, nullptr, nullptr, nullptr);
}
static void TakeMessages() {  // as Main::MainLoop does before each frame
    MSG message;
    PeekMessageA(&message, nullptr, 0, 0, PM_NOREMOVE);  // only looking is no turn yet: the journal is still closed
    Between([&] {
        while (PeekMessageA(&message, nullptr, 0, 0, PM_REMOVE)) TranslateMessage(&message), DispatchMessageA(&message);
    });
}
static void Input() {  // all of a second's frames read their input on a worker thread
    std::thread([] {
        for (int i = 0; i < 50; i++) {
            void* none = nullptr;
            g_clock += 20;
            CHECK(reinterpret_cast<UInt32 (*)(void*, void**, void*)>((*static_cast<void***>(g_sinks[0]))[1])(g_sinks[0], &none, g_dispatcher) == 0);
        }
    }).join();
}
static void Seconds(int count) {
    for (int i = 0; i < count; i++) {
        Input(), Asks(), TakeMessages();
        CHECK(g_texts == 0);
    }
}
static void Tell(UInt32 type) {
    SKSEMessagingInterface::Message message = {"SKSE", type, 0, nullptr};
    g_onMessage(&message);
}
static void Arrives(UInt64 connection, const char* name, const std::string& data) {
    const Received message = {"coop.quest-view.v1", data.data(), data.size(), {connection, name, false}, 3, 1};
    g_receive(&message, nullptr);
}
static std::string Last() { return g_sent.empty() ? "" : g_sent.back(); }

static HMODULE Load(const char* path) {
    const HMODULE dll = LoadLibraryA(path);
    if (!dll) printf("can't load %s (error %lu)\n", path, GetLastError()), exit(2);
    Replace(dll, "shell32.dll", "SHGetKnownFolderPath", FARPROC(NoDocuments));  // it logs to Documents
    Replace(dll, "kernel32.dll", "GetTickCount64", FARPROC(Clock));
    Replace(dll, "kernel32.dll", "Sleep", FARPROC(Pause));
    Replace(dll, "kernel32.dll", "GetModuleHandleW", FARPROC(Module));
    Replace(dll, "kernel32.dll", "GetProcAddress", FARPROC(Export));
    SKSEInterface skse = {};
    skse.runtimeVersion = 0x01064920;
    skse.QueryInterface = QueryInterface;
    skse.GetPluginHandle = [] { return PluginHandle(1); };
    g_messaging.RegisterListener = [](PluginHandle, const char*, SKSEMessagingInterface::EventCallback f) { g_onMessage = f; return true; };
    CHECK(reinterpret_cast<_SKSEPlugin_Load>(GetProcAddress(dll, "SKSEPlugin_Load"))(&skse));
    return dll;
}

int main(int, char** args) {
    setvbuf(stdout, nullptr, _IONBF, 0);  // so that a crash still shows what failed before it
    AddVectoredExceptionHandler(1, OnCrash);
    BuildWorld();
    const HWND window = MakeWindow();
    system("mkdir Data\\SkyrimTogetherReborn\\logs Data\\SKSE\\Plugins 2>nul & del Data\\SKSE\\Plugins\\*.test 2>nul");
    if (FILE* old = fopen(kFile, "wb")) fputs("from yesterday", old), fclose(old);
    const std::string copy = "second.dll";
    CopyFileA(args[1], copy.c_str(), FALSE);

    Load(args[1]);
    Tell(SKSEMessagingInterface::kMessage_DataLoaded);
    CHECK(At<UInt32>(g_dispatcher, 0x10) == 1 && g_receive);
    Await(g_newAsker);
    CHECK(File() == "window.coopQuestData&&coopQuestData({\"n\":0,\"test\":0,\"peers\":[]});\n");

    Quest storm("Before the Storm", 1, 1 | 1 << 11), siege("The Battle for <Alias=Fort>", 7), bounty(nullptr, 6);
    Quest names("Co-op Friends", 0, 1, false), done("Unbound", 1, 1 | 2), failed("Failed", 8, 1 | 0x40), stopped("Stopped", 8, 0);
    Show(storm, "Old news", 3), Show(storm, "Talk to the Jarl of Whiterun"), Show(names, "Friend");
    Show(done, "Finished"), Show(failed, "Too late"), Show(stopped, "Not running"), Show(siege, "Take <Alias=Fort>", 1, 5);
    Show(bounty, "Kill the giant"), Show(bounty, "Hidden", 0), Show(bounty, "Kill the giant"), Show(bounty, "Kill the bandits"), Show(bounty, "");

    // nothing without a player, a connection, or while a save loads
    Seconds(3);
    Pointer(0x031874F8, g_player), Seconds(3);
    CHECK(g_sent.empty());
    g_connected = true, g_open = {"Main Menu"}, Seconds(3);
    g_open = {}, Tell(SKSEMessagingInterface::kMessage_PreLoadGame), Seconds(3);
    CHECK(g_sent.empty());
    Tell(SKSEMessagingInterface::kMessage_PostLoadGame), Seconds(1);
    CHECK(g_sent.size() == 1 && g_flags == 3);
    CHECK(Last() == R"({"v":1,"quests":[{"n":"Before the Storm","t":1,"a":1,"o":["Talk to the Jarl of Whiterun"]},)"
                    R"({"n":"","t":6,"a":0,"o":["Kill the bandits","Kill the giant"]},)"
                    R"({"n":"The Battle for Fort Greymoor","t":7,"a":0,"o":["Take Fort Greymoor"]}],"more":0})");
    Seconds(28);
    CHECK(g_sent.size() == 1);
    Seconds(4);
    CHECK(g_sent.size() == 2);
    g_shown[1].state = 3, Show(storm, "Report to Farengar"), Seconds(4);
    CHECK(g_sent.size() == 3 && Last().find(R"("n":"Before the Storm","t":1,"a":1,"o":["Report to Farengar"])") != std::string::npos);

    // the other player's list
    Seconds(3);
    Arrives(7, "Anna", R"({"v":1,"quests":[],"more":0})"), Seconds(1);
    CHECK(File() == "window.coopQuestData&&coopQuestData({\"n\":1,\"test\":0,\"peers\":[{\"name\":\"Anna\",\"log\":\"{\\\"v\\\":1,\\\"quests\\\":[],\\\"more\\\":0}\"}]});\n");
    CHECK(g_sent.size() == 4);  // someone new gets ours at once
    Arrives(7, "Anna", "alert(1)"), Arrives(7, nullptr, ""), Seconds(1);
    CHECK(File().find("alert") == std::string::npos);
    if (FILE* reader = _fsopen(kFile, "rb", _SH_DENYWR)) {  // the panel is reading it right then
        Arrives(7, "Anna", R"({"v":1,"quests":[],"more":3})"), Seconds(1);
        fclose(reader);
        CHECK(File().find("\"n\":2") == std::string::npos);
    }
    Seconds(1);
    CHECK(File().find("\"n\":2") != std::string::npos);

    // a send that fails, then a dropped connection
    Seconds(40);
    size_t count = g_sent.size();
    g_result = 4, g_shown.pop_back(), Show(storm, "Get the Dragonstone"), Seconds(3), g_result = 0, Seconds(5);
    CHECK(g_sent.size() == count);
    Seconds(5);
    CHECK(g_sent.size() == count + 1 && Last().find("Get the Dragonstone") != std::string::npos);
    g_connected = false, Seconds(5), g_connected = true, Seconds(1);
    CHECK(g_sent.size() == count + 2);

    // no turn without a frame since the last one, and only one after a time in which the game took no messages
    int turns = g_turns;
    Asks(), TakeMessages(), Asks(), TakeMessages();
    CHECK(g_turns == turns);
    for (int i = 0; i < 5; i++) Input(), Asks();
    CHECK(g_turns == turns);
    TakeMessages();
    CHECK(g_turns == turns + 1);
    PostMessageA(window, WM_APP, 0, 0), TakeMessages();  // somebody else's message
    CHECK(g_turns == turns + 1);

    // the test switch: our own quests come back
    if (FILE* on = fopen("Data\\SKSE\\Plugins\\CoopQuestView.test", "wb")) fclose(on);
    At<UInt32>(g_dispatcher, 0x10) = 0;
    Load(copy.c_str());
    Tell(SKSEMessagingInterface::kMessage_DataLoaded), Await(g_newAsker), Seconds(2);
    CHECK(g_flags == 7 && File().find("\"test\":1,\"peers\":[{\"name\":\"Me\"") != std::string::npos && File().find("Get the Dragonstone") != std::string::npos);

    printf("  CoopQuestView.dll in a pretend game: %d checks, %d failed\n", g_checks, g_failed);
    ExitProcess(g_failed != 0);  // the DLL's threads still wait
}
