// Same Bodies: an SKSE plugin for Skyrim SE 1.6.1170 with Skyrim Together 1.8.4. bodies.h decides; this file
// connects it to the game. Built by tools/body_sync.py against the SKSE source in MO2/downloads.
//
// Skyrim Together keeps the reference of somebody else's corpse, and with it what is seen of it, where its owner has it.
// But the ragdoll, the solid part that the crosshair finds, falls by itself on every PC: it can end up elsewhere, or
// never get into the physics world at all. This plugin puts it into the world and to where the body is seen.
//
// It only ever touches the ragdoll of an actor that is dead and that another PC owns, on this PC alone. It sends nothing
// and leaves references, inventories and saves alone, so loot, quests and what Skyrim Together sends stay as they were.
//
// With a file named SameBodies.test next to the DLL it moves nothing at all and logs what it sees: see measure.h.
#include "skse64/GameAPI.h"
#include "skse64/GameData.h"
#include "skse64/GameForms.h"
#include "skse64/GameObjects.h"
#include "skse64/GameReferences.h"
#include "skse64/NiNodes.h"
#include "skse64/NiRTTI.h"
#include "skse64/PapyrusEvents.h"
#include "skse64/PluginAPI.h"
#include "skse64/gamethreads.h"
#include "skse64_common/skse_version.h"

#include <ShlObj.h>
#include <atomic>
#include <cstdarg>
#include <cstddef>
#include <fstream>
#include <map>
#include <set>
#include <string>
#include <thread>
#include <vector>

#include "bodies.h"

using namespace bodies;

namespace {

// ---------------------------------------------------------------- the game
// body_sync.py reads the "// id" comments and stops if the Address Library disagrees with an address.

typedef void* (*PhysicsWorld_t)(TESObjectCELL*);
typedef void (*Wake_t)(void* entity);
typedef char** Lists_t;
typedef const float* Scale_t;
RelocAddr<PhysicsWorld_t> g_physicsWorld(0x002B8D30);  // id 18995
RelocAddr<Wake_t> g_wake(0x00B2E300);                  // id 60849
RelocAddr<Lists_t> g_processLists(0x020F69B0);         // id 400315
RelocAddr<Scale_t> g_havokScale(0x017849DC);           // id 188105

// From CommonLibSSE's published layouts.
constexpr size_t kActorArrays[] = {0x30, 0x48, 0x60, 0x78};  // ProcessLists: high, low, middle high, middle low
constexpr size_t kWorldLock = 0xC598;                        // bhkWorld
constexpr size_t kNodeBody = 0x20, kHavokObject = 0x10;      // bhkNiCollisionObject.body, bhkRefObject.referencedObject
constexpr size_t kWorld = 0x10, kFilter = 0x4C;              // hkpWorldObject
constexpr size_t kMotion = 0x150;                            // hkpEntity
constexpr size_t kMotionType = 0x10, kPosition = 0x50, kRotation = 0x90, kVelocity = 0xE0;  // hkpMotion
constexpr size_t kGetManager = 2;                                                           // IAnimationGraphManagerHolder, virtual
constexpr size_t kReferences = 0x8, kGraphs = 0x40, kGraphCount = 0x50, kUpdateLock = 0xA0;  // BSAnimationGraphManager
constexpr size_t kGraphWorld = 0x238;                                                       // BShkbAnimationGraph
constexpr size_t kHasRagdoll = 1, kAddRagdollToWorld = 2;                                   // the same, virtual
constexpr size_t kGetPosition = 0x33, kGetRotation = 0x34, kSetPositionAndRotation = 0x37;  // bhkRigidBody, virtual
constexpr size_t kSetLinearVelocity = 0x10, kSetAngularVelocity = 0x11;                     // hkpMotion, virtual
constexpr UInt32 kLayer = 0x7F, kLiving = 8, kDead = 32;                                     // of the filter: what kind of thing it is
constexpr UInt8 kFixed = 5;                                                                 // hkpMotion type
static_assert(offsetof(Actor, race) == 0x1F8, "Actor");
static_assert(offsetof(TESObjectCELL, worldSpace) == 0x128, "TESObjectCELL");

// Skyrim Together makes room for its own data behind every actor. The last number holds who owns it.
constexpr size_t kOnlineFlags = 0x3AC;
constexpr UInt32 kRemote = 1, kPlayer = 2;

template <class T> T& At(void* object, size_t offset) { return *reinterpret_cast<T*>(static_cast<char*>(object) + offset); }
template <class F> F Virtual(void* object, size_t index) { return (*reinterpret_cast<F**>(object))[index]; }

// ---------------------------------------------------------------- log (Documents\My Games\...\SKSE\SameBodies.log)

FILE* g_log = nullptr;

void OpenLog() {
    PWSTR documents = nullptr;
    if (SUCCEEDED(SHGetKnownFolderPath(FOLDERID_Documents, 0, nullptr, &documents))) {
        const std::wstring path = std::wstring(documents) + L"\\My Games\\Skyrim Special Edition\\SKSE\\SameBodies.log";
        g_log = _wfsopen(path.c_str(), L"w", _SH_DENYWR);
        if (!g_log)  // a second game on the same PC, for tests
            g_log = _wfsopen((path.substr(0, path.size() - 4) + L"-2.log").c_str(), L"w", _SH_DENYWR);
    }
    CoTaskMemFree(documents);
}

void Log(const char* format, ...) {
    if (!g_log) return;
    SYSTEMTIME t;
    GetLocalTime(&t);
    fprintf(g_log, "%02d:%02d:%02d ", t.wHour, t.wMinute, t.wSecond);
    va_list args;
    va_start(args, format);
    vfprintf(g_log, format, args);
    va_end(args);
    fputc('\n', g_log);
    fflush(g_log);
}

double Now() { return GetTickCount64() / 1000.0; }

// ---------------------------------------------------------------- Skyrim Together

// kOnlineFlags is only right for the version this was written against, and reading it elsewhere would be reading
// somebody else's memory. The program this runs in must hold the two pieces of code that prove the layout.
bool KnownSkyrimTogether() {
    wchar_t path[MAX_PATH * 4];
    DWORD size = _countof(path);
    if (!QueryFullProcessImageNameW(GetCurrentProcess(), 0, path, &size)) return false;
    std::ifstream file(path, std::ios::binary);
    const std::string code((std::istreambuf_iterator<char>(file)), {});
    // actors are made 0x3B0 instead of 0x2B8 bytes long; IsRemote() is bit 0 of the number at +0xF4 of the extra part
    static const char room[] = "\x48\xC7\x84\x24\x88\x00\x00\x00\xB0\x03\x00\x00";
    static const char owner[] = "\x0F\xB6\x81\xF4\x00\x00\x00\x24\x01\xC3";
    return code.find(std::string(room, sizeof(room) - 1)) != std::string::npos &&
           code.find(std::string(owner, sizeof(owner) - 1)) != std::string::npos;
}

// ---------------------------------------------------------------- ragdolls

const char* ClassOf(void* object) {  // of anything made from NiObject, as the game itself calls it
    NiRTTI* type = static_cast<NiObject*>(object)->GetRTTI();
    return type && type->name ? type->name : "?";
}
bool Is(void* object, const char* name) {
    for (NiRTTI* type = static_cast<NiObject*>(object)->GetRTTI(); type; type = type->parent)
        if (type->name && !strcmp(type->name, name)) return true;
    return false;
}
constexpr const char* kRigidBody = "bhkRigidBody";  // or made from it: bhkRigidBodyT

// Everything in a skeleton that has something to collide with: f(node, collision object, the game's wrapper or nullptr)
template <class F> void Walk(NiAVObject* object, const F& f) {
    if (!object) return;
    if (char* collision = reinterpret_cast<char*>(object->unk040))
        if (Is(collision, "bhkNiCollisionObject")) f(object, collision, At<char*>(collision, kNodeBody));
    if (NiNode* node = object->GetAsNiNode())
        for (UInt16 i = 0; i < node->m_children.m_emptyRunStart; i++) Walk(node->m_children.m_data[i], f);
}

struct Bone {
    NiAVObject* node;
    char *wrapper, *body;  // the game's bhkRigidBody and Havok's own
};

// The parts of a ragdoll, whether or not they are in the physics world now (WorldLock::Holds tells). Many skeletons also
// have a node that keeps characters apart while they live ("CharacterBumper"): that is a phantom, a much smaller object
// without most of what is read and called here. A weapon or torch in the hand is solid too, but no part of the ragdoll;
// only the ragdoll's parts are blended with the animation.
std::vector<Bone> Collect(NiAVObject* root) {
    std::vector<Bone> bones;
    Walk(root, [&](NiAVObject* node, char* collision, char* wrapper) {
        if (!wrapper || !Is(collision, "bhkBlendCollisionObject") || !Is(wrapper, kRigidBody)) return;
        char* body = At<char*>(wrapper, kHavokObject);
        if (body && At<UInt8>(body, kMotion + kMotionType) != kFixed) bones.push_back({node, wrapper, body});
    });
    return bones;
}

// Read and written through the wrapper only: some bodies (bhkRigidBodyT, in atronachs, dwarven spiders and others) sit
// beside their bone, and the wrapper takes that into account in both directions.
Seat Solid(const Bone& bone) {
    typedef void (*Get_t)(void*, float*);
    alignas(16) float at[4] = {}, turn[4] = {};
    Virtual<Get_t>(bone.wrapper, kGetPosition)(bone.wrapper, at);
    Virtual<Get_t>(bone.wrapper, kGetRotation)(bone.wrapper, turn);
    const float unit = 1 / *g_havokScale;
    return {{at[0] * unit, at[1] * unit, at[2] * unit}, {turn[0], turn[1], turn[2], turn[3]}};
}
Seat Seen(const Bone& bone) {
    const NiTransform& t = bone.node->m_worldTransform;
    return {{t.pos.x, t.pos.y, t.pos.z}, FromMatrix(t.rot.data)};
}
float Speed(const Bone& bone) {
    const float* v = &At<float>(bone.body, kMotion + kVelocity);
    return Distance({v[0], v[1], v[2]}, {}) / *g_havokScale;
}

struct WorldLock {
    char* world;  // bhkWorld
    const bool write;
    WorldLock(TESObjectREFR* ref, bool write)
        : world(ref->parentCell ? static_cast<char*>(g_physicsWorld(ref->parentCell)) : nullptr), write(write) {
        if (world) write ? CALL_MEMBER_FN(Lock(), LockForWrite)() : CALL_MEMBER_FN(Lock(), LockForRead)();
    }
    ~WorldLock() {
        if (world) write ? CALL_MEMBER_FN(Lock(), UnlockWrite)() : CALL_MEMBER_FN(Lock(), UnlockRead)();
    }
    WorldLock(const WorldLock&) = delete;
    BSReadWriteLock* Lock() const { return &At<BSReadWriteLock>(world, kWorldLock); }
    bool Holds(const Bone& bone) const { return world && At<void*>(bone.body, kWorld) == At<void*>(world, kHavokObject); }
};

UInt32 LifeOf(Actor* actor) { return actor->actorState.flags04 >> 21 & 15; }  // 1 dying, 2 dead, 4 raised
UInt32 Owner(Actor* actor) { return At<UInt32>(actor, kOnlineFlags); }

// Dead and lying there: not raised by a spell (that counts as dead too, but walks).
bool IsBody(Actor* actor) {
    const bool raised = actor->actorState.flags08 >> 4 & 1;
    return actor->IsDead(1) && (LifeOf(actor) == 1 || LifeOf(actor) == 2) && !raised;
}

// What there is of a corpse here. `middle` is the first part from the skeleton's root down: everything hangs on it.
Corpse Look(Actor* actor, const std::vector<Bone>& bones) {
    Corpse c;
    c.ref = {actor->pos.x, actor->pos.y, actor->pos.z};
    c.turn = actor->rot.z;
    c.parts = int(bones.size());
    WorldLock lock(actor, false);
    for (const Bone& bone : bones) {
        if (!lock.Holds(bone)) continue;
        const float off = Distance(Solid(bone).at, Seen(bone).at);
        if (++c.solid == 1) c.apart = off, c.astray = Distance(Seen(bone).at, c.ref);
        c.worst = (std::max)(c.worst, off);
        c.speed = (std::max)(c.speed, Speed(bone));
    }
    return c;
}

// The ragdoll never got into the world. Its animation graph has the game's own function for that, which other mods
// (Precision, PLANCK) use as well. The animation event "Ragdoll" and a push do nothing to a corpse like this (tried).
// Its parts still count as those of somebody alive then, and whoever stands or lies next to it would push it away.
bool MakeSolid(Actor* actor, const std::vector<Bone>& bones) {
    for (const Bone& bone : bones)
        if (At<void*>(bone.body, kWorld)) return false;  // it is in some other cell's world: never into two
    char* manager = nullptr;
    void* holder = &actor->animGraphHolder;
    Virtual<bool (*)(void*, char**)>(holder, kGetManager)(holder, &manager);
    if (!manager) return false;
    void* const world = actor->parentCell ? g_physicsWorld(actor->parentCell) : nullptr;
    bool added = false;
    {
        SimpleLocker lock(&At<SimpleLock>(manager, kUpdateLock));
        // a small array: one graph is kept in place, more are elsewhere
        char** graphs = At<UInt32>(manager, kGraphs) >> 31 ? &At<char*>(manager, kGraphs + 8) : At<char**>(manager, kGraphs + 8);
        for (UInt32 i = 0; i < At<UInt32>(manager, kGraphCount); i++) {
            char* graph = graphs[i];
            if (!graph || !world || At<void*>(graph, kGraphWorld) != world || !Virtual<bool (*)(void*)>(graph, kHasRagdoll)(graph)) continue;
            for (const Bone& bone : bones) {
                UInt32& filter = At<UInt32>(bone.body, kFilter);
                if ((filter & kLayer) == kLiving) filter = (filter & ~kLayer) | kDead;
            }
            added |= Virtual<bool (*)(void*)>(graph, kAddRagdollToWorld)(graph);
        }
    }
    InterlockedDecrement(&At<LONG>(manager, kReferences));  // the one just given to us; the actor holds its own
    return added;
}

// The solid body goes to where the seen one is, in one piece: its parts keep their places among each other. Now and then
// what is seen has gone along with the solid part; then both go back to the reference. That is the middle of the body as
// it lies for its owner: there, the game keeps the two together.
void Move(Actor* actor, const std::vector<Bone>& bones, Do how) {
    typedef void (*Set2_t)(void*, float*, float*);
    typedef void (*Set_t)(void*, float*);
    WorldLock lock(actor, true);
    const float scale = *g_havokScale;
    const Bone* middle = nullptr;
    Seat from, to;
    for (const Bone& bone : bones) {
        if (!lock.Holds(bone)) continue;
        if (!middle) {
            middle = &bone, from = Solid(bone), to = Seen(bone);
            if (how != Do::PutRight) to.turn = from.turn;
            if (how == Do::BringBack) to.at = {actor->pos.x, actor->pos.y, actor->pos.z};
        }
        const Seat seat = Along(from, to, Solid(bone));
        alignas(16) float place[4] = {seat.at.x * scale, seat.at.y * scale, seat.at.z * scale, 0};
        alignas(16) float turn[4] = {seat.turn.x, seat.turn.y, seat.turn.z, seat.turn.w};
        alignas(16) float still[4] = {};
        Virtual<Set2_t>(bone.wrapper, kSetPositionAndRotation)(bone.wrapper, place, turn);
        Virtual<Set_t>(bone.body + kMotion, kSetLinearVelocity)(bone.body + kMotion, still);
        Virtual<Set_t>(bone.body + kMotion, kSetAngularVelocity)(bone.body + kMotion, still);
    }
    if (middle) g_wake(middle->body);  // the rest of the ragdoll wakes with it, then sleeps again
}

bool g_measure = false;
#include "measure.h"

Corpses g_corpses;

void Step() {
    if (!*g_thePlayer || !(*g_thePlayer)->parentCell) return;
    char* lists = *g_processLists;
    if (!lists) return;
    const double now = Now();
    std::set<UInt32> seen;
    for (size_t offset : kActorArrays) {
        auto& handles = At<tArray<UInt32>>(lists, offset);
        for (UInt32 i = 0; i < handles.count; i++) {
            NiPointer<TESObjectREFR> ref;
            UInt32 handle = handles.entries[i];
            if (handle) LookupREFRByHandle(handle, ref);
            if (!ref || ref->formType != kFormType_Character || ref == *g_thePlayer || !ref->GetNiNode()) continue;
            auto* actor = static_cast<Actor*>(ref.m_pObject);
            if (Owner(actor) & kPlayer || !seen.insert(actor->formID).second) continue;
            const std::vector<Bone> bones = IsBody(actor) ? Collect(actor->GetNiNode()) : std::vector<Bone>();
            if (g_measure) g_measuring.Saw(actor, offset, bones, now);
            if (bones.empty() || !(Owner(actor) & kRemote)) continue;
            const Corpse c = Look(actor, bones);
            const Do what = g_corpses.Look(actor->formID, c, now);
            if (what == Do::Nothing) continue;
            if (what == Do::MakeSolid) {
                const bool taken = !g_measure && MakeSolid(actor, bones);
                Log("%08X is seen but not solid%s", actor->formID, g_measure ? "" : taken ? ": making it so" : ": the game won't have it");
            } else {
                if (what == Do::BringBack)
                    Log("%08X is seen %.0f units from where it should be%s", actor->formID, c.astray, g_measure ? "" : ": brought back");
                else
                    Log("%08X is solid %.0f units from where it is seen, its middle %.0f%s", actor->formID, c.worst, c.apart,
                        g_measure ? "" : what == Do::PutRight ? ": put right" : ": shifted");
                if (!g_measure) Move(actor, bones, what);
            }
        }
    }
    g_corpses.Forget(now);
    if (g_measure) g_measuring.After(seen, now);
}

// The game's own thread runs this five times a second. A thread that only waits asks for it.
std::atomic<bool> g_asked{false};
SKSETaskInterface* g_tasks = nullptr;
SKSEMessagingInterface* g_messaging = nullptr;
struct Turn : TaskDelegate {
    void Run() override { g_asked = false, Step(); }
    void Dispose() override {}
} g_turn;

void OnMessage(SKSEMessagingInterface::Message* message) {
    if (message->type == SKSEMessagingInterface::kMessage_PreLoadGame) g_corpses.Clear();
    if (message->type != SKSEMessagingInterface::kMessage_DataLoaded) return;
    if (!KnownSkyrimTogether()) {
        Log("not running in Skyrim Together 1.8.4: doing nothing");
        return;
    }
    g_measure = SwitchIsThere();
    if (g_measure) {
        auto* crosshair = static_cast<EventDispatcher<SKSECrosshairRefEvent>*>(
            g_messaging->GetEventDispatcher(SKSEMessagingInterface::kDispatcher_CrosshairEvent));
        if (crosshair) crosshair->AddEventSink(&g_measuring);
        Log("MEASURING: SameBodies.test is there, so nothing is moved");
    }
    Log("ready");
    std::thread([] {
        for (;; Sleep(200))
            if (!g_asked.exchange(true)) g_tasks->AddTask(&g_turn);
    }).detach();
}

}  // namespace

extern "C" {

__declspec(dllexport) SKSEPluginVersionData SKSEPlugin_Version = {
    SKSEPluginVersionData::kVersion,
    1,
    "Same Bodies",
    "Skyrim Co-op",
    "",
    0,
    0,
    {RUNTIME_VERSION_1_6_1170, 0},  // fixed addresses: SKSE must refuse any other game version
    0,
};

__declspec(dllexport) bool SKSEPlugin_Load(const SKSEInterface* skse) {
    OpenLog();
    g_tasks = static_cast<SKSETaskInterface*>(skse->QueryInterface(kInterface_Task));
    g_messaging = static_cast<SKSEMessagingInterface*>(skse->QueryInterface(kInterface_Messaging));
    if (!g_tasks || !g_messaging || !g_messaging->RegisterListener(skse->GetPluginHandle(), "SKSE", OnMessage)) {
        Log("ERROR: SKSE's task or messaging interface is missing");
        return false;
    }
    Log("Same Bodies 2 loaded");
    return true;
}
}
