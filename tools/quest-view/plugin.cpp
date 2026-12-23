// Co-op Quest View: an SKSE plugin for Skyrim SE 1.6.1170. It reads the quests in this player's journal and sends them to
// the other players through STR Plugin Messaging API (installed for MorphSync Together already). What the others send goes
// into a small file that the panel in Skyrim Together's overlay shows (modlist/patches/str-quest-view). quests.h decides
// what and when; this file is the game side. Built by tools/quest_view.py against the SKSE source in MO2/downloads.
//
// Co-op: it only reads. No quest, stage, objective or save is ever changed, here or on the other PC.
#include "skse64/GameAPI.h"
#include "skse64/GameForms.h"
#include "skse64/GameInput.h"
#include "skse64/GameMenus.h"
#include "skse64/GameReferences.h"
#include "skse64/PluginAPI.h"
#include "skse64_common/skse_version.h"

#include <ShlObj.h>
#include <atomic>
#include <cstdarg>
#include <cstddef>
#include <mutex>
#include <thread>

#include "quests.h"

using namespace questview;

namespace {

// ---------------------------------------------------------------- the game

// The player's objectives, oldest first: what the journal and the compass are made from. Offsets as in Skyrim Together's
// client (PlayerCharacter::objectives) and CommonLibSSE.
struct ShownObjective {
    TESQuest::Objective* objective;
    UInt32 instance;
    UInt32 state;  // 0 hidden, 1 shown, 2 done, 3 done and shown, 4 failed, 5 failed and shown
};
static_assert(sizeof(ShownObjective) == 0x10 && offsetof(ShownObjective, state) == 0x0C, "ShownObjective");
constexpr size_t kPlayerObjectives = 0x588;
constexpr UInt32 kShown = 1;

static_assert(offsetof(TESQuest, unk050) == 0x50 && offsetof(TESQuest, unk0D8) == 0xD8 && offsetof(TESQuest, unk0E8) == 0xE8, "TESQuest");
static_assert(offsetof(TESQuest::Objective, owner) == 0x08, "TESQuest::Objective");
constexpr UInt16 kRunning = 1 << 0, kCompleted = 1 << 1, kFailed = 1 << 6, kTracked = 1 << 11;  // quest flags

// Both fill in the <Alias=...> and <Global=...> placeholders. Compass Navigation Overhaul uses the same two.
// quest_view.py reads the "// id" comments and stops if the Address Library disagrees with an address.
typedef void (*ObjectiveText_t)(const ShownObjective*, BSString& out);
typedef void (*FillIn_t)(BSString* text, const TESQuest*, UInt32 instance);
RelocAddr<ObjectiveText_t> g_objectiveText(0x0038AB30);  // id 23684
RelocAddr<FillIn_t> g_fillIn(0x00392B80);                // id 23897

FILE* g_log = nullptr;  // Documents\My Games\Skyrim Special Edition\SKSE\CoopQuestView.log

void OpenLog() {
    PWSTR documents = nullptr;
    if (SUCCEEDED(SHGetKnownFolderPath(FOLDERID_Documents, 0, nullptr, &documents))) {
        const std::wstring path = std::wstring(documents) + L"\\My Games\\Skyrim Special Edition\\SKSE\\CoopQuestView.log";
        g_log = _wfsopen(path.c_str(), L"w", _SH_DENYWR);
    }
    CoTaskMemFree(documents);
}

void Log(const char* format, ...) {
    if (!g_log) return;
    SYSTEMTIME t;
    GetLocalTime(&t);
    char line[512];
    va_list args;
    va_start(args, format);
    vsnprintf(line, sizeof(line), format, args);
    va_end(args);
    fprintf(g_log, "[%02u:%02u:%02u] %s\n", t.wHour, t.wMinute, t.wSecond, line);
    fflush(g_log);
}

std::string NameOf(TESQuest* quest, UInt32 instance) {
    const char* name = quest->fullName.name.data;
    if (!name) return "";
    if (!strchr(name, '<')) return name;
    BSString text;  // the civil war's sieges are called "The Battle for <Alias=Fort>"
    CALL_MEMBER_FN(&text, Set)(name, 0);
    g_fillIn(&text, quest, instance);
    return text.Get();
}

// The journal's open quests, newest first.
std::vector<Quest> ReadJournal() {
    const auto& shown = *reinterpret_cast<const tArray<ShownObjective>*>(reinterpret_cast<const char*>(*g_thePlayer) + kPlayerObjectives);
    std::vector<Quest> quests;
    std::vector<TESQuest*> seen;
    for (UInt32 i = shown.entries ? shown.count : 0; i-- > 0;) {
        const ShownObjective& entry = shown.entries[i];
        if (entry.state != kShown || !entry.objective || !entry.objective->owner) continue;
        TESQuest* quest = entry.objective->owner;
        const UInt16 flags = quest->unk0D8.flags;
        if (!(flags & kRunning) || (flags & (kCompleted | kFailed))) continue;
        // A quest without stages is a helper (Co-op Friend Compass's names). Skyrim Together leaves those out as well.
        if (!quest->unk0E8.unk0 && !quest->unk0E8.unk4) continue;
        BSString text;
        g_objectiveText(&entry, text);
        const std::string objective = text.Get();
        if (objective.empty()) continue;
        const auto at = std::find(seen.begin(), seen.end(), quest);
        if (at == seen.end()) {
            seen.push_back(quest);
            quests.push_back({NameOf(quest, entry.instance), quest->unk0D8.type, (flags & kTracked) != 0, {objective}});
            continue;
        }
        auto& objectives = quests[at - seen.begin()].objectives;
        if (std::find(objectives.begin(), objectives.end(), objective) == objectives.end()) objectives.push_back(objective);
    }
    return quests;
}

bool IsOpen(const char* menu) {
    BSFixedString name(menu);
    const bool open = MenuManager::GetSingleton()->IsMenuOpen(&name);
    name.Release();
    return open;
}

// ---------------------------------------------------------------- STR Plugin Messaging API, interface 2

struct Target {
    UInt32 kind;
    UInt64 connection;
    const char* name;
};
struct Received {
    const char* channel;
    const void* data;
    size_t size;
    struct {
        UInt64 connection;
        const char* name;  // as the server knows it
        bool isHost;
    } sender;
    UInt32 flags;
    UInt64 sequence;
};
struct Messaging {
    UInt32 version;
    UInt32 (*registerChannel)(const char* channel, void (*callback)(const Received*, void*), void* data, UInt64* handle);
    UInt32 (*unregisterChannel)(UInt64 handle);
    UInt32 (*send)(const char* channel, Target target, const void* data, size_t size, UInt32 flags);
};
static_assert(offsetof(Received, flags) == 0x30, "Received");
constexpr UInt32 kMessagingVersion = 2, kOk = 0, kAllPlayers = 4;
constexpr UInt32 kReliable = 1, kOrdered = 2, kLoopback = 4;
constexpr char kChannel[] = "coop.quest-view.v1";

const Messaging* g_messaging = nullptr;
bool (*g_isConnected)() = nullptr;

// ---------------------------------------------------------------- state

// Skyrim Together's own logs folder: per player, outside the mod check, and the panel can load a script from it.
constexpr wchar_t kFile[] = L"Data\\SkyrimTogetherReborn\\logs\\coop-quest-data.js";
constexpr wchar_t kTestSwitch[] = L"Data\\SKSE\\Plugins\\CoopQuestView.test";  // exists: your own quests come back to you

std::mutex g_mutex;  // for these three: messages arrive on the messaging mod's thread
Sharing g_sharing;
Peers g_peers;
bool g_unsaved = true;  // a file from the last session must not stay

bool g_test = false;
std::atomic<bool> g_loading{false};

void OnReceive(const Received* message, void*) {
    if (!message || !message->data || !message->size) return;
    const std::string name = message->sender.name ? message->sender.name : "";
    std::lock_guard<std::mutex> lock(g_mutex);
    const auto news = g_peers.Receive(message->sender.connection, name, std::string(static_cast<const char*>(message->data), message->size));
    if (news == Peers::News::Refused) Log("ignored a message that isn't a quest list (%zu bytes)", message->size);
    if (news == Peers::News::SomeoneNew) {
        g_sharing.SomeoneNew();
        Log("got the first quest list from connection %llu", message->sender.connection);
    }
    if (news == Peers::News::Changed || news == Peers::News::SomeoneNew) g_unsaved = true;
}

// Fails while the panel is reading the file; the next second it works.
void SaveNews() {
    static int failures = 0;
    std::lock_guard<std::mutex> lock(g_mutex);
    if (!g_unsaved) return;
    FILE* file = _wfsopen(kFile, L"wb", _SH_DENYWR);
    const std::string content = g_peers.File(g_test);
    g_unsaved = !file || fwrite(content.data(), 1, content.size(), file) != content.size();
    if (file && fclose(file)) g_unsaved = true;
    failures = g_unsaved ? failures + 1 : 0;
    if (failures == 10) Log("ERROR: can't write %ls; the panel doesn't get the quests", kFile);
}

void Share(double now) {
    const auto quests = ReadJournal();
    const std::string message = Message(quests);
    {
        std::lock_guard<std::mutex> lock(g_mutex);
        if (!g_sharing.Due(message, now)) return;
    }
    // Not under the lock: with the test switch on, our own message may come straight back
    const UInt32 result = g_messaging->send(kChannel, {kAllPlayers, 0, nullptr}, message.data(), message.size(),
                                            kReliable | kOrdered | (g_test ? kLoopback : 0));
    static UInt32 lastResult = ~0u;
    static size_t lastCount = 0;
    if (result != lastResult || quests.size() != lastCount) {
        if (result == kOk) Log("shared %zu open quests (%zu bytes)", quests.size(), message.size());
        else Log("can't share quests now (result %u)", result);
    }
    lastResult = result, lastCount = quests.size();
    std::lock_guard<std::mutex> lock(g_mutex);
    g_sharing.Sent(message, now, result == kOk);
}

// Once a second, on the game's main thread between two frames.
void Tick(double now) {
    if (g_loading || !*g_thePlayer) return;
    SaveNews();
    if (g_isConnected && !g_isConnected()) {
        std::lock_guard<std::mutex> lock(g_mutex);
        g_sharing.Offline();
        return;
    }
    if (!IsOpen("Main Menu") && !IsOpen("Loading Menu")) Share(now);
}

// ---------------------------------------------------------------- the game's main thread
// The journal may be read only there. Scripts change it on the game's worker threads, in the middle of a frame, and a new
// objective can move the whole list in memory. Input is read on a worker thread in the same frames, so an input event is
// no safe moment, and neither are SKSE's tasks (worker threads as well). The main thread waits for the workers in each
// frame, and takes the messages of the game's window between two frames. So a message for that window brings us there,
// the way the test driver does it (tools/test-driver/plugin.cpp).

std::atomic<DWORD> g_inputThread{0};  // set in every frame; 0: no frame since we last looked
std::atomic<bool> g_due{false};       // several messages may wait while the game is busy: one turn is enough for them
UINT g_turn = 0;                      // our message

class EveryFrame : public BSTEventSink<InputEvent> {
public:
    EventResult ReceiveEvent(InputEvent**, InputEventDispatcher*) override {
        g_inputThread = GetCurrentThreadId();
        return kEvent_Continue;
    }
};
EveryFrame g_everyFrame;

LRESULT CALLBACK OnTaken(int code, WPARAM how, LPARAM l) {  // Windows calls this for each message the main thread takes
    MSG* message = reinterpret_cast<MSG*>(l);
    if (code == HC_ACTION && how & PM_REMOVE && message->message == g_turn) {
        message->hwnd = nullptr;  // the window needn't see it
        if (g_due.exchange(false)) Tick(GetTickCount64() / 1000.0);
    }
    return CallNextHookEx(nullptr, code, how, l);
}

HWND GameWindow() {
    static HWND window = nullptr;
    if (window && IsWindow(window)) return window;
    window = nullptr;
    EnumWindows([](HWND w, LPARAM) -> BOOL {
        DWORD owner = 0;
        wchar_t name[64] = {};
        GetWindowThreadProcessId(w, &owner);
        if (owner != GetCurrentProcessId() || !GetClassNameW(w, name, _countof(name))) return TRUE;
        if (wcscmp(name, L"Skyrim Together") && wcscmp(name, L"Skyrim Special Edition")) return TRUE;  // the second: plain SKSE
        window = w;
        return FALSE;
    }, 0);
    return window;
}

bool Watch(HWND window, DWORD inputThread) {
    const DWORD thread = GetWindowThreadProcessId(window, nullptr);
    const bool ok = SetWindowsHookExA(WH_GETMESSAGE, OnTaken, nullptr, thread) != nullptr;
    if (ok) Log("quests are read on thread %lu, the one of the game's window; input comes on thread %lu", thread, inputThread);
    else Log("ERROR: can't watch the messages of the game's window (%lu); quests are not shared", GetLastError());
    return ok;
}

// Asks for a turn once a second, while the game makes frames. A thread of its own does that, and it never ends: Windows
// drops the hook together with the thread that made it. It touches nothing of the game.
void Ask() {
    for (;; Sleep(1000)) {
        const DWORD inputThread = g_inputThread.exchange(0);
        const HWND window = inputThread ? GameWindow() : nullptr;
        if (!window) continue;
        static const bool watching = Watch(window, inputThread);
        if (!watching) return;
        g_due = true;
        PostMessageW(window, g_turn, 0, 0);
    }
}

void Start() {
    g_test = GetFileAttributesW(kTestSwitch) != INVALID_FILE_ATTRIBUTES;
    if (g_test) Log("TEST: %ls is there, so your own quests come back to you as another player's", kTestSwitch);
    SaveNews();
    const HMODULE api = GetModuleHandleW(L"STRPluginMessagingAPI.dll");
    const auto query = reinterpret_cast<UInt32 (*)(UInt32, const Messaging**)>(
        api ? GetProcAddress(api, "STR_QueryPluginMessagingInterface") : nullptr);
    if (!query || query(kMessagingVersion, &g_messaging) != kOk || !g_messaging) {
        g_messaging = nullptr;
        Log("ERROR: STR Plugin Messaging API is missing or another version; quests are not shared");
        return;
    }
    if (const HMODULE bridge = GetModuleHandleW(L"STRPluginMessagingBridge.dll"))
        g_isConnected = reinterpret_cast<bool (*)()>(GetProcAddress(bridge, "STRPM_IsSTRSessionConnected"));
    UInt64 handle = 0;
    const UInt32 result = g_messaging->registerChannel(kChannel, OnReceive, nullptr, &handle);
    InputEventDispatcher* dispatcher = InputEventDispatcher::GetSingleton();
    if (result != kOk || !dispatcher) {
        Log("ERROR: can't listen for quest lists (result %u, dispatcher %s)", result, dispatcher ? "ok" : "missing");
        return;
    }
    g_turn = RegisterWindowMessageW(L"CoopQuestView");
    dispatcher->AddEventSink(&g_everyFrame);
    std::thread(Ask).detach();
    Log("ready%s", g_isConnected ? "" : " (the messaging mod can't tell whether we are connected; trying anyway)");
}

void OnMessage(SKSEMessagingInterface::Message* message) {
    switch (message->type) {
    case SKSEMessagingInterface::kMessage_DataLoaded: Start(); break;
    case SKSEMessagingInterface::kMessage_PreLoadGame: g_loading = true; break;
    case SKSEMessagingInterface::kMessage_PostLoadGame:
    case SKSEMessagingInterface::kMessage_NewGame: g_loading = false; break;
    }
}

}  // namespace

extern "C" {

__declspec(dllexport) SKSEPluginVersionData SKSEPlugin_Version = {
    SKSEPluginVersionData::kVersion,
    1,
    "Co-op Quest View",
    "Skyrim Co-op",
    "",
    0,
    0,
    {RUNTIME_VERSION_1_6_1170, 0},  // fixed addresses: SKSE must refuse any other game version
    0,
};

__declspec(dllexport) bool SKSEPlugin_Load(const SKSEInterface* skse) {
    OpenLog();
    auto* messaging = static_cast<SKSEMessagingInterface*>(skse->QueryInterface(kInterface_Messaging));
    if (!messaging || !messaging->RegisterListener(skse->GetPluginHandle(), "SKSE", OnMessage)) {
        Log("ERROR: SKSE's messaging interface is missing");
        return false;
    }
    Log("Co-op Quest View 1 loaded");
    return true;
}
}
