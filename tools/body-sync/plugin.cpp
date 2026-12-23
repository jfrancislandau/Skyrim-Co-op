// Same Bodies: an SKSE plugin for Skyrim SE 1.6.1170 with Skyrim Together 1.8.4. bodies.h decides; this file
// connects it to the game and to the other PCs. Built by tools/body_sync.py against the SKSE source in MO2/downloads.
//
// It only ever moves the ragdoll of an actor that is dead and that another PC owns. It never touches references,
// inventories or saves, so loot, quests and what Skyrim Together sends stay exactly as they were.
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
#include <mutex>
#include <set>
#include <thread>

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
constexpr size_t kGetPosition = 0x33, kGetRotation = 0x34, kSetPositionAndRotation = 0x37;  // bhkRigidBody, virtual
constexpr size_t kSetLinearVelocity = 0x10, kSetAngularVelocity = 0x11;                     // hkpMotion, virtual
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

// The part of STR Plugin Messaging API 0.10's interface that is used here.
struct Channel {
    typedef UInt32 (*Callback_t)(const void* message, void*);
    struct Target { UInt32 kind; UInt64 connection; const char* name; };
    struct Incoming { const char* channel; const void* data; size_t size; };
    struct Interface {
        UInt32 version;
        UInt32 (*registerChannel)(const char*, void (*)(const Incoming*, void*), void*, UInt64* handle);
        UInt32 (*unregisterChannel)(UInt64);
        UInt32 (*send)(const char*, Target, const void*, size_t, UInt32 flags);
    };
    static constexpr UInt32 kEverybody = 4, kReliableInOrder = 3;
    static constexpr const char* kName = "coop.same-bodies.1";

    const Interface* api = nullptr;
    bool (*connected)() = nullptr;  // asking first keeps the messaging mod from logging every try while playing alone
    std::mutex mutex;
    std::vector<Message> arrived;  // the callback runs on a thread of its own; the game thread empties this

    bool Open() {
        HMODULE dll = GetModuleHandleW(L"STRPluginMessagingAPI.dll");
        typedef UInt32 (*Query_t)(UInt32, const Interface**);
        auto query = dll ? reinterpret_cast<Query_t>(GetProcAddress(dll, "STR_QueryPluginMessagingInterface")) : nullptr;
        if (!query || query(2, &api) != 0 || !api) return api = nullptr, false;
        UInt64 handle = 0;
        const UInt32 result = api->registerChannel(kName, [](const Incoming* m, void* self) {
            Message message;
            if (!m || !m->data || !Unpack(m->data, m->size, message)) return;
            auto* channel = static_cast<Channel*>(self);
            std::lock_guard<std::mutex> lock(channel->mutex);
            if (channel->arrived.size() < 500) channel->arrived.push_back(std::move(message));
        }, this, &handle);
        if (result != 0) Log("ERROR: the messaging mod refused the channel (%u)", result), api = nullptr;
        if (HMODULE bridge = GetModuleHandleW(L"STRPluginMessagingBridge.dll"))
            connected = reinterpret_cast<bool (*)()>(GetProcAddress(bridge, "STRPM_IsSTRSessionConnected"));
        return api != nullptr;
    }
    std::vector<Message> Take() {
        std::lock_guard<std::mutex> lock(mutex);
        return std::exchange(arrived, {});
    }
} g_channel;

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

// The parts of a ragdoll, whether or not they are in the physics world now (WorldLock::Holds tells). Many skeletons also have a node that keeps characters apart while they live
// ("CharacterBumper"): that is a phantom, a much smaller object without most of what is read and called here.
std::vector<Bone> Collect(NiAVObject* root) {
    std::vector<Bone> bones;
    Walk(root, [&](NiAVObject* node, char*, char* wrapper) {
        if (!node->m_name || !wrapper || !Is(wrapper, kRigidBody)) return;
        char* body = At<char*>(wrapper, kHavokObject);
        if (body && At<UInt8>(body, kMotion + kMotionType) != kFixed) bones.push_back({node, wrapper, body});
    });
    return bones;
}

// Read and written through the wrapper only: some bodies (bhkRigidBodyT, in atronachs, dwarven spiders and others) sit
// beside their bone, and the wrapper takes that into account in both directions.
Part Where(const Bone& bone) {
    typedef void (*Get_t)(void*, float*);
    alignas(16) float at[4] = {}, turn[4] = {};
    Virtual<Get_t>(bone.wrapper, kGetPosition)(bone.wrapper, at);
    Virtual<Get_t>(bone.wrapper, kGetRotation)(bone.wrapper, turn);
    const float unit = 1 / *g_havokScale;
    return {Hash(bone.node->m_name), {at[0] * unit, at[1] * unit, at[2] * unit}, {turn[0], turn[1], turn[2], turn[3]}};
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

Body Look(Actor* actor, const std::vector<Bone>& bones) {
    Body body;
    TESObjectCELL* cell = actor->parentCell;
    body.who = {actor->formID, actor->race ? actor->race->formID : 0,
                !cell ? 0 : cell->worldSpace ? cell->worldSpace->formID : cell->formID,
                {actor->pos.x, actor->pos.y, actor->pos.z}};
    body.remote = (Owner(actor) & kRemote) != 0;
    if (bones.empty()) return body;
    WorldLock lock(actor, false);
    for (const Bone& bone : bones) {
        if (!lock.Holds(bone)) continue;
        const Part part = Where(bone);
        if (!Good(part, body.who.ref)) continue;
        body.pose.push_back(part);
        body.speed = (std::max)(body.speed, Speed(bone));
    }
    return body;
}

bool g_measure = false;
#include "measure.h"

class Skyrim : public Game {
public:
    bool Send(const Message& m) override {
        if (!g_channel.api || (g_channel.connected && !g_channel.connected())) return false;
        const std::string data = Pack(m);
        return g_channel.api->send(Channel::kName, {Channel::kEverybody, 0, nullptr}, data.data(), data.size(),
                                   Channel::kReliableInOrder) == 0;
    }

    bool Place(const Body& body, const Pose& pose) override {
        if (g_measure) {
            Log("%08X would be laid down like its owner's now, %.0f units off", body.who.id, Apart(body.pose, pose));
            return false;
        }
        TESForm* form = LookupFormByID(body.who.id);
        Actor* actor = form && form->formType == kFormType_Character ? static_cast<Actor*>(form) : nullptr;
        if (!actor) return true;
        const std::vector<Bone> bones = Collect(actor->GetNiNode());
        WorldLock lock(actor, true);
        const float scale = *g_havokScale;
        char* moved = nullptr;
        for (const Bone& bone : bones) {
            if (!lock.Holds(bone)) continue;
            const std::uint32_t name = Hash(bone.node->m_name);
            const auto to = std::find_if(pose.begin(), pose.end(), [name](const Part& p) { return p.name == name; });
            if (to == pose.end()) continue;
            alignas(16) float place[4] = {to->at.x * scale, to->at.y * scale, to->at.z * scale, 0};
            alignas(16) float turn[4] = {to->turn.x, to->turn.y, to->turn.z, to->turn.w};
            alignas(16) float still[4] = {};
            typedef void (*Set2_t)(void*, float*, float*);
            typedef void (*Set_t)(void*, float*);
            Virtual<Set2_t>(bone.wrapper, kSetPositionAndRotation)(bone.wrapper, place, turn);
            Virtual<Set_t>(bone.body + kMotion, kSetLinearVelocity)(bone.body + kMotion, still);
            Virtual<Set_t>(bone.body + kMotion, kSetAngularVelocity)(bone.body + kMotion, still);
            moved = bone.body;
        }
        if (moved) g_wake(moved);  // the rest of the ragdoll wakes with it, then sleeps again
        Log("%08X laid down like its owner's, %.0f units off", body.who.id, Apart(body.pose, pose));
        return true;
    }

    void Note(const Body& body, const char* text) override { Log("%08X %s", body.who.id, text); }

    void Matched(const Message& m, const Body* body, float off) override {
        const char* what = m.kind == Kind::Ask ? "question" : m.rests ? "news" : "news (still moving)";
        if (!body) Log("%s about %08X: no such body here", what, m.who.id);
        else if (m.kind == Kind::Ask) Log("%s about %08X: that is %08X here, reference %.1f off", what, m.who.id, body->who.id, off);
        else Log("%s about %08X: that is %08X here, reference %.1f off, body %.0f off", what, m.who.id, body->who.id,
                 Distance(m.who.ref, body->who.ref), Apart(m.pose, body->pose));
    }
};
Skyrim g_game;
Bodies g_bodies;
std::set<UInt32> g_alive;  // actors seen alive, to know a death from a body that was here before

void Step() {
    if (!*g_thePlayer || !(*g_thePlayer)->parentCell) return;
    char* lists = *g_processLists;
    if (!lists) return;
    std::vector<Body> dead, others;
    std::set<UInt32> alive, seen;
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
            Body body = Look(actor, bones);
            if (g_measure) g_measuring.Saw(actor, offset, bones, Now());
            if (body.pose.empty()) {  // alive, raised, or its ragdoll isn't there yet
                alive.insert(actor->formID);
                others.push_back(std::move(body));
                continue;
            }
            if (g_alive.count(actor->formID)) g_bodies.Died(actor->formID);
            dead.push_back(std::move(body));
        }
    }
    g_alive.swap(alive);
    if (g_measure) g_measuring.After(seen, Now());
    for (const Message& m : g_channel.Take()) {
        if (g_measure) g_measuring.News(m, dead, others);
        g_bodies.Receive(m, Now());
    }
    g_bodies.Step(g_game, dead, others, Now());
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
    if (message->type == SKSEMessagingInterface::kMessage_PreLoadGame) g_bodies.Clear(), g_alive.clear();
    if (message->type != SKSEMessagingInterface::kMessage_DataLoaded) return;
    if (!KnownSkyrimTogether()) {
        Log("not running in Skyrim Together 1.8.4: doing nothing");
        return;
    }
    if (!g_channel.Open()) {
        Log("ERROR: STR Plugin Messaging API is missing: doing nothing");
        return;
    }
    g_measure = SwitchIsThere();
    if (g_measure) {
        auto* crosshair = static_cast<EventDispatcher<SKSECrosshairRefEvent>*>(
            g_messaging->GetEventDispatcher(SKSEMessagingInterface::kDispatcher_CrosshairEvent));
        if (crosshair) crosshair->AddEventSink(&g_measuring);
        Log("MEASURING: SameBodies.test is there, so nothing is moved");
    }
    Log("ready%s", g_channel.connected ? "" : " (the messaging mod can't tell whether we are connected; trying anyway)");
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
    Log("Same Bodies 1 loaded");
    return true;
}
}
