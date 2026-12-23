// Loads the finished SameBodies.dll into a pretend Skyrim with corpses in it. body_sync.py builds and runs this on
// every build, before the DLL is written to the mod: test_dll.exe <dll> <plain|together|measure>
//
// As in test_spell_hotkeys_dll.cpp, a large empty block stands where the game would be, with pretend functions and
// objects at the game's own addresses, and every offset is written out by hand from the published layouts instead of
// taken from the headers the DLL is built with. The same file with /DMESSAGING is both DLLs of the pretend messaging mod.
#include "skse64/PluginAPI.h"
#include "skse64/gamethreads.h"

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <fstream>
#include <map>
#include <string>
#include <vector>

#ifdef MESSAGING
static const void* g_interface;
extern "C" __declspec(dllexport) void Use(const void* i) { g_interface = i; }
extern "C" __declspec(dllexport) UInt32 STR_QueryPluginMessagingInterface(UInt32 version, const void** out) {
    *out = g_interface;
    return version == 2 && g_interface ? 0 : 2;
}
extern "C" __declspec(dllexport) bool STRPM_IsSTRSessionConnected() { return *static_cast<const bool*>(g_interface); }
#else

static int g_failed = 0, g_checks = 0;
#define CHECK(what)                                          \
    do {                                                     \
        ++g_checks;                                          \
        if (!(what)) {                                       \
            ++g_failed;                                      \
            printf("FAILED line %d: %s\n", __LINE__, #what); \
        }                                                    \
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
template <size_t N> struct Object { alignas(16) char bytes[N] = {}; operator void*() { return bytes; } };
static void Unexpected() { printf("the DLL called a game function this test doesn't have\n"), exit(2); }
struct Calls {
    void* f[0x130];
    Calls() { for (void*& call : f) call = Unexpected; }
};

// ---------------------------------------------------------------- the pretend game

constexpr float kScale = 0.0142875f;
static ULONGLONG g_clock = 5000000;
static int g_locks = 0, g_locked = 0, g_reading = 0, g_woken = 0, g_moved = 0;
static Calls g_actorCalls, g_nodeCalls, g_wrapperCalls, g_offsetCalls, g_phantomCalls, g_collisionCalls, g_spCollisionCalls, g_motionCalls;
static Object<0xC600> g_physics;
static Object<0x20> g_havokWorld, g_otherWorld;
static Object<0x148> g_cell, g_interior;
static Object<0x360> g_worldspace;
static Object<0x4E0> g_race;
static Object<0x140> g_lists;
static std::vector<UInt32> g_handles[4];
static std::map<UInt32, void*> g_refs;  // handle and form id are the same number here

struct Class { const char* name; const Class* parent; };  // NiRTTI
static const Class kObject{"NiObject", nullptr}, kNiCollision{"bhkNiCollisionObject", &kObject},
    kBlendCollision{"bhkBlendCollisionObject", &kNiCollision}, kSPCollision{"bhkSPCollisionObject", &kNiCollision},
    kWorldObject{"bhkWorldObject", &kObject}, kRigid{"bhkRigidBody", &kWorldObject}, kRigidT{"bhkRigidBodyT", &kRigid},
    kPhantom{"bhkSimpleShapePhantom", &kWorldObject};
template <const Class* C> const Class* ClassOf(void*) { return C; }

static char* Exactly(size_t size) {  // memory of this size; reading one byte more ends the test
    const size_t pages = (size + 0xFFF) & ~size_t(0xFFF);
    char* page = static_cast<char*>(VirtualAlloc(nullptr, pages + 0x1000, MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE));
    DWORD old;
    VirtualProtect(page + pages, 0x1000, PAGE_NOACCESS, &old);
    return page + pages - size;
}
static char* Phantom() {  // hkpSimpleShapePhantom, in the world like any other
    char* phantom = Exactly(0x1C0);
    At<void*>(phantom, 0x10) = g_havokWorld;
    return phantom;
}

struct Limb {
    Object<0x130> node;
    Object<0x40> collision;
    Object<0x60> wrapper;
    Object<0x300> body;
    std::string name;
};
struct Npc {
    Object<0x3B0> actor;
    std::vector<Limb*> limbs;
    std::vector<void*> children;
    Limb* bumper;
    bool dead = false, loaded = true;
    Npc(UInt32 id, const char* const* names, int count, float x, UInt32 flags) {
        At<void*>(actor, 0) = g_actorCalls.f;
        At<UInt32>(actor, 0x14) = id, At<UInt8>(actor, 0x1A) = 62;
        At<UInt32>(actor, 0x28) = 1;  // reference count
        At<float>(actor, 0x54) = x, At<float>(actor, 0x58) = 200, At<float>(actor, 0x5C) = 30;
        At<void*>(actor, 0x60) = g_cell, At<void*>(actor, 0x1F8) = g_race;
        At<UInt32>(actor, 0x3AC) = flags;
        for (int i = 0; i < count; i++) Grow(names[i]);
        // and what a skeleton has besides its ragdoll: the bumper, as in character assets/skeleton.nif, a collision
        // object without anything in it, and one whose wrapper is empty
        bumper = Grow("CharacterBumper");
        At<void*>(bumper->collision, 0) = g_spCollisionCalls.f;
        At<void*>(bumper->wrapper, 0) = g_phantomCalls.f, At<void*>(bumper->wrapper, 0x10) = Phantom();
        At<void*>(Grow("Nothing 1")->collision, 0x20) = nullptr;
        At<void*>(Grow("Nothing 2")->wrapper, 0x10) = nullptr;
        for (int i = 0; i < 3; i++) limbs.pop_back();
        Lie(x);
        g_refs[id] = actor;
    }
    Limb* Grow(const char* name) {
        auto* l = new Limb;
        l->name = name;
        At<void*>(l->node, 0) = g_nodeCalls.f, At<const char*>(l->node, 0x10) = l->name.c_str();
        At<void*>(l->node, 0x40) = l->collision;
        At<void*>(l->collision, 0) = g_collisionCalls.f, At<void*>(l->collision, 0x20) = l->wrapper;
        At<void*>(l->wrapper, 0) = g_wrapperCalls.f, At<void*>(l->wrapper, 0x10) = l->body;
        At<void*>(l->body, 0x10) = g_havokWorld;
        At<void*>(l->body, 0x150) = g_motionCalls.f, At<UInt8>(l->body, 0x160) = 1;
        children.push_back(limbs.empty() ? nullptr : static_cast<void*>(l->node));  // a gap in the list is normal
        limbs.push_back(l);
        At<void*>(limbs[0]->node, 0x118) = children.data();
        At<UInt16>(limbs[0]->node, 0x122) = static_cast<UInt16>(children.size());
        return l;
    }
    void Die() { dead = true, At<UInt32>(actor, 0xC8) = 2u << 21 | 0x40; }
    void Rise(UInt32 life, UInt32 rising) {  // still "dead" to the game
        At<UInt32>(actor, 0xC8) = life << 21, At<UInt32>(actor, 0xCC) = rising << 4;
    }
    float* Place(int i) { return &At<float>(limbs[i]->body, 0x1A0); }
    float* Turn(int i) { return &At<float>(limbs[i]->body, 0x1E0); }
    float* Speed(int i) { return &At<float>(limbs[i]->body, 0x230); }
    void Lie(float x) {
        for (int i = 0; i < int(limbs.size()); i++) {
            Place(i)[0] = (x + 10 * i) * kScale, Place(i)[1] = 200 * kScale, Place(i)[2] = 35 * kScale;
            Turn(i)[0] = Turn(i)[1] = 0, Turn(i)[2] = 0.6f, Turn(i)[3] = 0.8f;
            for (int k = 0; k < 3; k++) At<float>(limbs[i]->node, 0x7C + 0x24 + 4 * k) = Place(i)[k] / kScale;  // drawn there too
            const float turned[] = {0.28f, -0.96f, 0, 0.96f, 0.28f, 0, 0, 0, 1}, straight[] = {1, 0, 0, 0, 1, 0, 0, 0, 1};
            memcpy(&At<float>(limbs[i]->node, 0x7C), i == 3 ? straight : turned, 36);  // all but one as their body is
        }
    }
};
static std::vector<Npc*> g_npcs;
static Npc* Of(void* actor) {
    for (Npc* n : g_npcs) if (n->actor == actor) return n;
    return nullptr;
}

static bool IsDead(void* self, UInt8 one) { CHECK(one == 1); Npc* n = Of(self); return n && n->dead; }
static void* Get3D(void* self) { Npc* n = Of(self); return n && n->loaded ? static_cast<void*>(n->limbs[0]->node) : nullptr; }
static void* AsNode(void* self) { return At<void*>(self, 0x118) ? self : nullptr; }
static bool Aligned(void* p) { return (reinterpret_cast<size_t>(p) & 15) == 0; }
static bool HasWorld(void* wrapper) { return At<void*>(At<void*>(wrapper, 0x10), 0x10) == static_cast<void*>(g_havokWorld); }
constexpr float kBeside = 25 * kScale;  // how far a bhkRigidBodyT sits beside its bone in this test
static void Get(void* wrapper, float* out, size_t at, float beside) {
    CHECK(g_reading + g_locked == 1 && Aligned(out) && HasWorld(wrapper));
    memcpy(out, &At<float>(At<void*>(wrapper, 0x10), at), 16);
    out[0] -= beside;
}
static void GetPosition(void* wrapper, float* out) { Get(wrapper, out, 0x1A0, 0); }
static void GetPositionT(void* wrapper, float* out) { Get(wrapper, out, 0x1A0, kBeside); }
static void GetRotation(void* wrapper, float* out) { Get(wrapper, out, 0x1E0, 0); }
static void SetPositionAndRotation(void* wrapper, float* place, float* turn) {
    CHECK(g_locked == 1 && Aligned(place) && Aligned(turn) && HasWorld(wrapper));
    memcpy(&At<float>(At<void*>(wrapper, 0x10), 0x1A0), place, 16), memcpy(&At<float>(At<void*>(wrapper, 0x10), 0x1E0), turn, 16);
    ++g_moved;
}
static void SetPositionAndRotationT(void* wrapper, float* place, float* turn) {
    SetPositionAndRotation(wrapper, place, turn);
    At<float>(At<void*>(wrapper, 0x10), 0x1A0) += kBeside;
}
static void SetLinear(void* motion, float* v) { CHECK(g_locked == 1); memcpy(&At<float>(motion, 0xE0), v, 16); }
static void SetAngular(void* motion, float* v) { CHECK(g_locked == 1); memcpy(&At<float>(motion, 0xF0), v, 16); }
static void Wake(void*) { CHECK(g_locked == 1); ++g_woken; }
static void* PhysicsWorld(void* cell) { CHECK(cell == g_cell || cell == g_interior); return g_physics; }
static void Lock(void* lock) { CHECK(lock == g_physics.bytes + 0xC598 && g_locked + g_reading == 0); ++g_locks, ++g_locked; }
static void Unlock(void*) { --g_locked; }
static void LockRead(void* lock) { CHECK(lock == g_physics.bytes + 0xC598 && g_locked + g_reading == 0); ++g_reading; }
static void UnlockRead(void*) { --g_reading; }
static void AddSink(void* dispatcher, void* sink) { At<void*>(dispatcher, 0) = sink; }
static bool RefByHandle(UInt32* handle, void** out) {
    if (!g_refs.count(*handle)) return false;
    *out = g_refs[*handle];
    ++At<UInt32>(*out, 0x28);
    return true;
}
static void* LookupForm(UInt32 id) { return g_refs.count(id) ? g_refs[id] : nullptr; }
static ULONGLONG WINAPI Clock() { return g_clock; }

static void BuildWorld() {
    DWORD old;
    VirtualProtect(g_world, sizeof(g_world), PAGE_EXECUTE_READWRITE, &old);
    Function(0x001795F0, RefByHandle), Function(0x001E01A0, LookupForm), Function(0x002B8D30, PhysicsWorld);
    Function(0x00B2E300, Wake), Function(0x00CC9140, Lock), Function(0x00CC9390, Unlock);
    Function(0x00CC90C0, LockRead), Function(0x00CC9380, UnlockRead), Function(0x005DC8C0, AddSink);
    *reinterpret_cast<void**>(Address(0x020F69B0)) = g_lists;
    *reinterpret_cast<float*>(Address(0x017849DC)) = kScale;
    g_actorCalls.f[0x99] = IsDead, g_actorCalls.f[0x70] = Get3D, g_nodeCalls.f[3] = AsNode;
    g_collisionCalls.f[2] = ClassOf<&kBlendCollision>, g_spCollisionCalls.f[2] = ClassOf<&kSPCollision>;
    g_wrapperCalls.f[2] = ClassOf<&kRigid>, g_offsetCalls.f[2] = ClassOf<&kRigidT>, g_phantomCalls.f[2] = ClassOf<&kPhantom>;
    g_wrapperCalls.f[0x33] = GetPosition, g_offsetCalls.f[0x33] = GetPositionT;
    g_wrapperCalls.f[0x34] = g_offsetCalls.f[0x34] = GetRotation;
    g_wrapperCalls.f[0x37] = SetPositionAndRotation, g_offsetCalls.f[0x37] = SetPositionAndRotationT;
    g_motionCalls.f[0x10] = SetLinear, g_motionCalls.f[0x11] = SetAngular;
    At<void*>(g_physics, 0x10) = g_havokWorld;
    At<UInt32>(g_worldspace, 0x14) = 0x3C, At<UInt32>(g_race, 0x14) = 0x13746;
    At<void*>(g_cell, 0x128) = g_worldspace, At<UInt32>(g_interior, 0x14) = 0x1234;
}
static void ShowLists() {
    const size_t at[] = {0x30, 0x48, 0x60, 0x78};
    for (int i = 0; i < 4; i++) {
        At<void*>(g_lists, at[i]) = g_handles[i].data();
        At<UInt32>(g_lists, at[i] + 0x10) = UInt32(g_handles[i].size());
    }
}

// ---------------------------------------------------------------- pretend SKSE and messaging mod

static SKSEMessagingInterface::EventCallback g_onMessage;
static SKSEMessagingInterface g_messaging;
static SKSETaskInterface g_tasks;
static TaskDelegate* volatile g_task;
static void* QueryInterface(UInt32 id) {
    return id == kInterface_Messaging ? (void*)&g_messaging : id == kInterface_Task ? (void*)&g_tasks : nullptr;
}

struct Incoming { const char* channel; const void* data; size_t size; UInt64 rest[6]; };
struct Target { UInt32 kind; UInt64 connection; const char* name; };
static void (*g_receive)(const Incoming*, void*);
static void* g_user;
static std::string g_channel;
static std::vector<std::string> g_sent;
static UInt32 g_answer = 0;
static int g_tries = 0;
static bool g_connected = true;
static UInt32 Register(const char* channel, void (*f)(const Incoming*, void*), void* user, UInt64* handle) {
    g_channel = channel, g_receive = f, g_user = user, *handle = 7;
    return 0;
}
static UInt32 Send(const char* channel, Target target, const void* data, size_t size, UInt32 flags) {
    CHECK(g_channel == channel && target.kind == 4 && flags == 3 && g_connected);
    ++g_tries;
    if (g_answer == 0) g_sent.emplace_back(static_cast<const char*>(data), size);
    return g_answer;
}
static struct { UInt32 version = 2; void* f[6] = {(void*)Register, nullptr, (void*)Send}; } g_api;

static std::wstring g_documents;  // a folder of this run's own
static HRESULT WINAPI Documents(const GUID&, DWORD, HANDLE, PWSTR* path) {
    *path = static_cast<PWSTR>(CoTaskMemAlloc(2 * (g_documents.size() + 1)));
    wcscpy_s(*path, g_documents.size() + 1, g_documents.c_str());
    return S_OK;
}
static std::string LogText(const wchar_t* name) {
    std::ifstream in(g_documents + L"\\My Games\\Skyrim Special Edition\\SKSE\\" + name);
    return {std::istreambuf_iterator<char>(in), {}};
}
static size_t Count(const std::string& text, const char* what) {
    size_t n = 0;
    for (size_t at = 0; (at = text.find(what, at)) != std::string::npos; at++) n++;
    return n;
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

// ---------------------------------------------------------------- the tests

static void Run(double seconds) {
    for (int i = 0; i < seconds * 5; i++) g_clock += 200, ShowLists(), g_task->Run();
    CHECK(g_locked == 0 && g_reading == 0);
}
static void Deliver(const std::string& data) {  // on another thread's stack in real life; the bytes are only lent
    char* lent = Exactly(data.size());
    memcpy(lent, data.data(), data.size());
    Incoming m = {g_channel.c_str(), lent, data.size()};
    g_receive(&m, g_user);
    DWORD old;
    if (!data.empty()) VirtualProtect(lent, data.size(), PAGE_NOACCESS, &old);
}
static void Tell(SKSEMessagingInterface& , UInt32 type) {
    SKSEMessagingInterface::Message m = {"SKSE", type, 0, nullptr};
    g_onMessage(&m);
}

// With SameBodies.test next to the DLL: nothing is moved, and the log tells enough to see why bodies differ.
static void Measure(Npc& mine, Npc& theirs, void* sink) {
    mine.Die(), mine.Lie(1100), theirs.Die();
    Run(1);
    At<void*>(theirs.limbs[4]->body, 0x10) = g_otherWorld;  // as when a corpse is carried off
    At<float>(theirs.limbs[2]->node, 0x7C + 0x24) += 70;    // drawn elsewhere than where it is solid
    Run(1.5);
    CHECK(g_sent.size() == 1);
    std::string news = g_sent.at(0);
    At<UInt32>(&news[0], 4) = 0x1A6A5, At<float>(&news[0], 16) = 2000;
    Deliver(news);
    struct { void* ref; } event = {theirs.actor};
    (*static_cast<void (***)(void*, void*, void*)>(sink))[1](sink, &event, nullptr);
    Run(30);
    CHECK(g_moved == 0 && g_locks == 0 && g_woken == 0);
    g_handles[0] = {0x14, 0x1A6A5}, g_handles[2].clear();  // mine is loaded but in no list
    event.ref = mine.actor;
    Run(1);
    (*static_cast<void (***)(void*, void*, void*)>(sink))[1](sink, &event, nullptr);
    CHECK(LogText(L"SameBodies.log").empty());  // the first game on this PC has that one open
    const std::string log = LogText(L"SameBodies-2.log");
    CHECK(Count(log, "MEASURING: SameBodies.test is there") == 1 && Count(log, "would be laid down") == 1);
    CHECK(Count(log, "'CharacterBumper' bhkSPCollisionObject > bhkSimpleShapePhantom; bone") == 4);  // both, twice
    CHECK(Count(log, "'NPC COM' bhkBlendCollisionObject > bhkRigidBodyT; motion 1, layer 0; bone") == 4);
    CHECK(Count(log, "motion 1, layer 0, in ANOTHER WORLD; bone") == 1);
    CHECK(Count(log, "turned 74; Havok") == 4 && Count(log, "turned 0; Havok") == 4 * 4 - 1);  // one is drawn unturned
    CHECK(Count(log, "THEIRS, dead here 0 s, race 00013746, list 30, life 2; reference 2000.0 200.0 30.0") >= 1);
    CHECK(Count(log, "seen and solid at most 70.0 apart ('NPC Pelvis')") > 10 && Count(log, "MINE") > 10);
    CHECK(Count(log, "A 0001A6A4 '' MINE, alive, race 00013746, list 30, life 0; reference 1000.0 200.0 30.0, 1000 from the player") == 1);
    CHECK(Count(log, "A 0001A6A5 '' THEIRS, alive") == 1);
    CHECK(Count(log, "crosshair ON IT") > 10 && Count(log, "C 0001A6A5, a corpse\n") == 1);
    CHECK(Count(log, "C 0001A6A4, a corpse THE MOD DOES NOT SEE\n") == 1);
    CHECK(Count(log, "L 0001A6A4 is in no process list any more, but its body is loaded (life 2)") == 1);
    CHECK(Count(log, "M news about 0001A6A5, race 00013746, in 0000003C") == 1 && Count(log, "closest here: 0001A6A5, reference 0.0 off") == 1);
    if (g_failed) printf("%s\n", log.c_str());
}

int main(int, char** argv) {
    const std::string mode = argv[2];
    const bool together = mode != "plain";
    BuildWorld();
    wchar_t here[MAX_PATH];
    GetCurrentDirectoryW(MAX_PATH, here);
    g_documents = std::wstring(here) + L"\\" + std::wstring(mode.begin(), mode.end()) + L"-documents";
    std::wstring folder = g_documents;
    CreateDirectoryW(folder.c_str(), nullptr);
    for (const wchar_t* part : {L"\\My Games", L"\\Skyrim Special Edition", L"\\SKSE"}) CreateDirectoryW((folder += part).c_str(), nullptr);
    FILE* first = mode == "measure" ? _wfsopen((folder + L"\\SameBodies.log").c_str(), L"w", _SH_DENYWR) : nullptr;
    HMODULE api = LoadLibraryA("STRPluginMessagingAPI.dll");
    if (!api) return printf("the pretend messaging mod is missing\n"), 2;
    reinterpret_cast<void (*)(const void*)>(GetProcAddress(api, "Use"))(&g_api);
    HMODULE bridge = LoadLibraryA("STRPluginMessagingBridge.dll");
    if (!bridge) return printf("the pretend messaging bridge is missing\n"), 2;
    reinterpret_cast<void (*)(const void*)>(GetProcAddress(bridge, "Use"))(&g_connected);
    HMODULE dll = LoadLibraryA(argv[1]);
    if (!dll) return printf("cannot load %s (%lu)\n", argv[1], GetLastError()), 2;
    Replace(dll, "shell32.dll", "SHGetKnownFolderPath", FARPROC(Documents));
    Replace(dll, "kernel32.dll", "GetTickCount64", FARPROC(Clock));
    SKSEInterface skse = {};
    skse.QueryInterface = QueryInterface;
    skse.GetPluginHandle = [] { return PluginHandle(1); };
    g_messaging.RegisterListener = [](PluginHandle, const char*, SKSEMessagingInterface::EventCallback f) { g_onMessage = f; return true; };
    static Object<0x58> crosshair;
    g_messaging.GetEventDispatcher = [](UInt32 id) { return id == SKSEMessagingInterface::kDispatcher_CrosshairEvent ? static_cast<void*>(crosshair) : nullptr; };
    g_tasks.AddTask = [](TaskDelegate* task) { g_task = task; };
    CHECK(reinterpret_cast<bool (*)(const SKSEInterface*)>(GetProcAddress(dll, "SKSEPlugin_Load"))(&skse) && g_onMessage);
    Tell(g_messaging, SKSEMessagingInterface::kMessage_DataLoaded);
    for (int i = 0; i < (together ? 100 : 8) && !g_task; i++) Sleep(50);
    if (!together) {  // the solo test profile, or a Skyrim Together that keeps its data elsewhere: hands off
        CHECK(!g_task && g_channel.empty());
        printf("  %d checks, %d failed without Skyrim Together 1.8.4\n", g_checks, g_failed);
        return g_failed != 0;
    }
    CHECK(g_task && g_channel == "coop.same-bodies.1");
    if (!g_task) return 1;
    g_task->Run();  // the main menu: no player yet

    const char* names[] = {"NPC Root", "NPC COM", "NPC Pelvis", "NPC Spine", "NPC Head"};
    Npc player(0x14, names, 5, 0, 0), mine(0x1A6A4, names, 5, 1000, 0), theirs(0x1A6A5, names, 5, 2000, 1), friend_(0xFF000801, names, 5, 3000, 3);
    g_npcs = {&player, &mine, &theirs, &friend_};
    *reinterpret_cast<void**>(Address(0x031874F8)) = player.actor;
    g_handles[0] = {0x14, 0x1A6A4, 0, 0x1A6A5}, g_handles[2] = {0xFF000801, 0xDEAD, 0x1A6A5};  // empty, dangling, twice
    for (Npc* n : g_npcs) At<void*>(n->limbs[1]->wrapper, 0) = g_offsetCalls.f;  // one part sits beside its bone
    Run(2);
    CHECK(g_sent.empty());
    CHECK((At<void*>(crosshair, 0) != nullptr) == (mode == "measure"));
    if (mode == "measure") {
        Measure(mine, theirs, At<void*>(crosshair, 0));
        fclose(first);
        printf("  the measuring mode: %d checks, %d failed\n", g_checks, g_failed);
        fflush(stdout);
        TerminateProcess(GetCurrentProcess(), g_failed != 0);
    }

    // one I own dies and rolls: told once, when it rests, in game units
    mine.Die(), mine.Speed(3)[0] = 200 * kScale, mine.Lie(1100);
    Run(3);
    CHECK(g_sent.empty());
    mine.Speed(3)[0] = 0;
    Run(2);
    CHECK(g_sent.size() == 1);
    Run(20);
    CHECK(g_sent.size() == 1 && g_moved == 0);
    std::string said = g_sent.at(0);
    CHECK(said.size() == 28 + 5 * 24);  // the ragdoll, and nothing of the bumper
    CHECK(said[2] == 1 && said[3] == 5);  // it rests; five parts
    CHECK(std::fabs(At<float>(&said[0], 28 + 24 + 4) - (1110 - 25)) < 0.1f);  // where the bone is, not the part beside it
    CHECK(At<UInt32>(&said[0], 4) == 0x1A6A4 && At<UInt32>(&said[0], 8) == 0x13746 && At<UInt32>(&said[0], 12) == 0x3C);
    CHECK(At<float>(&said[0], 16) == 1000 && std::fabs(At<float>(&said[0], 28 + 24 * 4 + 4) - 1140) < 0.1f);

    // the same news about one that is theirs: laid down exactly like that, at rest, and nothing else of it changes
    theirs.Die(), theirs.Speed(2)[1] = 3, theirs.Speed(2)[4 + 2] = 5;  // it moves and spins
    std::string news = said;
    At<UInt32>(&news[0], 4) = 0x1A6A5;
    for (int i = 0; i < 5; i++) At<float>(&news[0], 28 + 24 * i + 4) += 1500;  // from 1100 to 2600
    theirs.limbs[2]->name = "npc pelvis";  // the game loaded another spelling first here
    At<float>(&news[0], 16) = 2000;
    const std::string before(theirs.actor.bytes, sizeof(theirs.actor.bytes));
    Deliver(news);
    Run(2);
    CHECK(g_moved == 5 && g_locks == 1 && g_woken == 1);
    for (int i = 0; i < 5; i++) {
        CHECK(std::fabs(theirs.Place(i)[0] / kScale - (2600 + 10 * i)) < 0.1f && std::fabs(theirs.Place(i)[2] / kScale - 35) < 0.1f);
        CHECK(std::fabs(theirs.Turn(i)[2] - 0.6f) < 0.001f && theirs.Speed(i)[1] == 0 && theirs.Speed(i)[4 + 2] == 0);
    }
    CHECK(before == std::string(theirs.actor.bytes, sizeof(theirs.actor.bytes)));
    Run(60);
    CHECK(g_moved == 5 && g_locks == 1 && g_sent.size() == 1);  // and it is left alone after that

    // a part that is fixed, in no world, or in another cell's world is neither told about nor moved
    struct { size_t at; UInt64 value; } odd[] = {{0x160, 5}, {0x10, 0}, {0x10, reinterpret_cast<UInt64>(g_otherWorld.bytes)}};
    for (const auto& o : odd) {
        const UInt64 was = At<UInt64>(theirs.limbs[3]->body, o.at);
        o.at == 0x160 ? void(At<UInt8>(theirs.limbs[3]->body, 0x160) = 5) : void(At<UInt64>(theirs.limbs[3]->body, o.at) = o.value);
        theirs.Lie(2000), g_moved = 0;
        Deliver(news), Run(1);
        CHECK(g_moved == 4 && std::fabs(theirs.Place(3)[0] / kScale - 2030) < 0.1f && std::fabs(theirs.Place(4)[0] / kScale - 2640) < 0.1f);
        At<UInt64>(theirs.limbs[3]->body, o.at) = was;
        Run(3);
    }
    theirs.Lie(2600), g_moved = 5, g_woken = 1, g_locks = 1;

    // news about my own bodies or about a player is not acted on, and rubbish is not read
    At<UInt32>(&news[0], 4) = 0x1A6A4, Deliver(news);
    friend_.Die(), At<UInt32>(&news[0], 4) = 0xFF000801, Deliver(news);
    Deliver(""), Deliver("rubbish"), Deliver(news.substr(0, 60)), Deliver(std::string(5000, '\xFF'));
    Run(40);
    CHECK(g_moved == 5 && g_sent.size() == 1);

    // its 3D goes and comes back somewhere else: ask, get an answer
    theirs.loaded = false;
    Run(2);
    theirs.loaded = true, theirs.Lie(2000);
    Run(5);
    CHECK(g_sent.size() == 2 && g_sent[1].size() == 28 && g_sent[1][1] == 2);
    At<UInt32>(&news[0], 4) = 0x1A6A5, Deliver(news);
    Run(2);
    CHECK(std::fabs(theirs.Place(0)[0] / kScale - 2600) < 0.1f);

    // asked about mine: say it again, also when nobody was connected or the messaging mod refused; no storm of tries
    std::string ask = g_sent[1];
    At<UInt32>(&ask[0], 4) = 0x1A6A4;
    g_tries = 0, g_answer = 4, Deliver(ask), Run(12);
    CHECK(g_sent.size() == 2 && g_tries == 3);
    g_answer = 0, g_connected = false, g_tries = 0, Run(20);
    CHECK(g_sent.size() == 2 && g_tries == 0);
    g_connected = true, Run(5);
    CHECK(g_sent.size() == 3 && g_sent[2].size() == said.size());

    // raised from the dead it walks about: nobody moves it or tells of it until it falls again
    mine.Lie(5000), theirs.Lie(5000);
    for (const UInt32 life : {4u, 2u}) {  // up already, or on the way up
        theirs.Rise(life, life == 2), mine.Rise(life, life == 2);
        Deliver(news), Run(35);
        CHECK(g_moved == 10 && g_sent.size() == 3);
    }
    mine.Die(), At<UInt32>(mine.actor, 0xCC) = 0, mine.dead = false;  // the game itself says no
    Run(3);
    CHECK(g_sent.size() == 3);
    At<UInt32>(mine.actor, 0xCC) = 0, mine.Die();
    Run(2);
    CHECK(g_sent.size() == 4);

    // each of the game's lists counts, also indoors, and a ragdoll may turn up a moment after the death
    for (int list = 0; list < 4; list++) {
        Npc* n = new Npc(0x2000 + list, names, 5, 4000, 0);
        g_npcs.push_back(n), At<void*>(n->actor, 0x60) = g_interior;
        g_handles[list].push_back(0x2000 + list);
        Run(1);
        for (Limb* l : n->limbs) At<void*>(l->body, 0x10) = nullptr;
        n->Die(), Run(1);
        CHECK(g_sent.size() == size_t(4 + list));
        for (Limb* l : n->limbs) At<void*>(l->body, 0x10) = g_havokWorld;
        Run(2);
        CHECK(g_sent.size() == size_t(5 + list) && At<UInt32>(&g_sent.back()[0], 4) == 0x2000u + list);
        CHECK(At<UInt32>(&g_sent.back()[0], 12) == 0x1234);
    }

    // a save is loaded in which somebody who lives now is long dead: nothing to tell
    Npc old(0x3000, names, 5, 7000, 0);
    g_npcs.push_back(&old), g_handles[3].push_back(0x3000);
    Run(1);
    Tell(g_messaging, SKSEMessagingInterface::kMessage_PreLoadGame);
    old.Die(), Run(3);
    CHECK(g_sent.size() == 8);

    // a spawned one: the friend standing there is no body, and a living one of its kind next to it is not meant either
    Npc wolf(0xFF000C01, names, 5, 6000, 1), pack(0xFF000C02, names, 5, 6040, 1);
    g_npcs.push_back(&wolf), g_npcs.push_back(&pack);
    g_handles[1].push_back(0xFF000C01), g_handles[1].push_back(0xFF000C02);
    wolf.Die();
    std::string spawned = news;
    At<UInt32>(&spawned[0], 4) = 0xFF000A01, At<float>(&spawned[0], 16) = 6040;
    g_moved = 0, Deliver(spawned), Run(2);
    CHECK(g_moved == 0);
    At<UInt32>(&spawned[0], 4) = 0xFF000A02, At<float>(&spawned[0], 16) = 6001;
    Deliver(spawned), Run(1);
    CHECK(g_moved == 5 && std::fabs(wolf.Place(0)[0] / kScale - 2600) < 0.1f);
    const std::string log = LogText(L"SameBodies.log");
    CHECK(Count(log, "news about FF000A02: that is FF000C01 here, reference 1.0 off") == 1);
    CHECK(Count(log, "MEASURING") == 0 && Count(log, "ERROR") == 0);

    for (Npc* n : g_npcs) CHECK(At<UInt32>(n->actor, 0x28) == 1);  // every reference was given back
    Tell(g_messaging, SKSEMessagingInterface::kMessage_PreLoadGame);
    for (auto& list : g_handles) list.clear();
    Run(1);
    printf("  the finished DLL in a pretend game: %d checks, %d failed\n", g_checks, g_failed);
    fflush(stdout);
    TerminateProcess(GetCurrentProcess(), g_failed != 0);  // the DLL's thread never ends
}
#endif
