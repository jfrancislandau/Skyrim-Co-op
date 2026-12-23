// The measuring mode, for tests: with a file named SameBodies.test next to SameBodies.dll, the mod still exchanges
// news with the other PC but moves nothing, and SameBodies.log tells what it sees. plugin.cpp includes this.
//
//   A  an actor turned up here, alive or dead: its id (for the console), who owns it, and its reference.
//   N  one node of a corpse with a collision object: what classes it is made of, and where the bone is seen, where the
//      game says its body is, and what the numbers in Havok's own object say. Once at death and again 10 s later.
//   T  a corpse over time: its reference, what is seen of it, what is solid of it, how far those are apart, how far the
//      player is from each, and whether the crosshair finds it. Every second for 20 s, then when something changed,
//      and every 2 s while the player stands near it.
//   C  the crosshair found something else.
//   L  a corpse with a loaded body that is in none of the game's process lists, where the mod would miss it.
//   M  a message from another PC: what it is about and what here is closest to that.

bool SwitchIsThere() {
    HMODULE self = nullptr;
    wchar_t path[MAX_PATH * 4] = {};
    GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
                       reinterpret_cast<LPCWSTR>(&SwitchIsThere), &self);
    const DWORD size = GetModuleFileNameW(self, path, _countof(path));
    if (size < 4 || size >= _countof(path)) return false;
    return GetFileAttributesW((std::wstring(path, size - 4) + L".test").c_str()) != INVALID_FILE_ATTRIBUTES;
}

struct Measuring : BSTEventSink<SKSECrosshairRefEvent> {
    struct Corpse {
        double first = 0, next = 0;
        int nodes = 0;
        Vec ref, bone, body;
        bool lost = false;
    };
    std::map<UInt32, Corpse> corpses;
    std::set<UInt32> everybody;
    UInt32 crosshair = 0;
    int left = 20000;  // lines, so that a long evening can't fill the disk

    bool Room() {
        if (left > 0 && --left == 0) Log("MEASURING: that is enough lines; start the game again for more");
        return left > 0;
    }
    static Vec At3(const NiPoint3& p) { return {p.x, p.y, p.z}; }

    EventResult ReceiveEvent(SKSECrosshairRefEvent* event, EventDispatcher<SKSECrosshairRefEvent>*) override {
        TESObjectREFR* ref = event ? event->crosshairRef.m_pObject : nullptr;
        const UInt32 id = ref ? ref->formID : 0;
        if (id != crosshair && Room()) {
            if (!ref) Log("C nothing");
            else Log("C %08X%s", id, corpses.count(id) ? ", a corpse"
                                     : ref->formType == kFormType_Character && static_cast<Actor*>(ref)->IsDead(1)
                                         ? ", a corpse THE MOD DOES NOT SEE" : "");
        }
        crosshair = id;
        return kEvent_Continue;
    }

    static float Turned(const NiMatrix33& bone, const Quat& q) {  // degrees between the two
        const float m[3][3] = {
            {1 - 2 * (q.y * q.y + q.z * q.z), 2 * (q.x * q.y - q.z * q.w), 2 * (q.x * q.z + q.y * q.w)},
            {2 * (q.x * q.y + q.z * q.w), 1 - 2 * (q.x * q.x + q.z * q.z), 2 * (q.y * q.z - q.x * q.w)},
            {2 * (q.x * q.z - q.y * q.w), 2 * (q.y * q.z + q.x * q.w), 1 - 2 * (q.x * q.x + q.y * q.y)}};
        float trace = 0;
        for (int i = 0; i < 3; i++) for (int j = 0; j < 3; j++) trace += m[i][j] * bone.data[i][j];
        return std::acos((std::max)(-1.f, (std::min)(1.f, (trace - 1) / 2))) * 57.29578f;
    }

    void Nodes(Actor* actor) {
        WorldLock lock(actor, false);
        Walk(actor->GetNiNode(), [&](NiAVObject* node, char* collision, char* wrapper) {
            if (!Room()) return;
            const char* name = node->m_name ? node->m_name : "";
            const Vec seen = At3(node->m_worldTransform.pos);
            char* body = wrapper ? At<char*>(wrapper, kHavokObject) : nullptr;
            if (!body || !Is(wrapper, kRigidBody)) {  // nothing else is known to be safe to read
                Log("N   '%s' %s > %s%s; bone %.1f %.1f %.1f", name, ClassOf(collision), wrapper ? ClassOf(wrapper) : "nothing",
                    wrapper && !body ? " > nothing" : "", seen.x, seen.y, seen.z);
                return;
            }
            const Bone bone{node, wrapper, body};
            const UInt32 motion = At<UInt8>(body, kMotion + kMotionType), layer = At<UInt32>(body, kFilter) & 0x7F;
            if (!lock.Holds(bone)) {
                Log("N   '%s' %s > %s; motion %u, layer %u, in %s; bone %.1f %.1f %.1f", name, ClassOf(collision), ClassOf(wrapper),
                    motion, layer, At<void*>(body, kWorld) ? "ANOTHER WORLD" : "NO WORLD", seen.x, seen.y, seen.z);
                return;
            }
            const Part part = Where(bone);
            const float* raw = &At<float>(body, kMotion + kPosition);
            const float unit = 1 / *g_havokScale;
            const Vec inside{raw[0] * unit, raw[1] * unit, raw[2] * unit};
            Log("N   '%s' %s > %s; motion %u, layer %u; bone %.1f %.1f %.1f; body %.1f %.1f %.1f, %.1f off, turned %.0f; "
                "Havok %.1f %.1f %.1f, %.1f off",
                name, ClassOf(collision), ClassOf(wrapper), motion, layer, seen.x, seen.y, seen.z, part.at.x, part.at.y, part.at.z, Distance(seen, part.at),
                Turned(node->m_worldTransform.rot, part.turn), inside.x, inside.y, inside.z, Distance(seen, inside));
        });
    }

    void Saw(Actor* actor, size_t list, const std::vector<Bone>& bones, double now) {
        const UInt32 id = actor->formID;
        const char* name = actor->baseForm && actor->baseForm->formType == kFormType_NPC
                               ? static_cast<TESNPC*>(actor->baseForm)->fullName.name.data : nullptr;
        const char* owner = Owner(actor) & kRemote ? "THEIRS" : "MINE";
        if (everybody.insert(id).second && Room())
            Log("A %08X '%s' %s, %s, race %08X, list %02X, life %u; reference %.1f %.1f %.1f, %.0f from the player", id, name ? name : "",
                owner, actor->IsDead(1) ? "dead" : "alive", actor->race ? actor->race->formID : 0, UInt32(list), LifeOf(actor),
                actor->pos.x, actor->pos.y, actor->pos.z, Distance(At3(actor->pos), At3((*g_thePlayer)->pos)));
        if (!IsBody(actor)) {
            corpses.erase(id);
            return;
        }
        auto [it, fresh] = corpses.try_emplace(id);
        Corpse& c = it->second;
        if (fresh) c.first = now;
        const double age = now - c.first;
        const Vec ref = At3(actor->pos), player = At3((*g_thePlayer)->pos), root = At3(actor->GetNiNode()->m_worldTransform.pos);
        Vec bone, body;
        const char *middle = "none", *worst = "none";
        float apart = 0, speed = 0;
        UInt32 parts = 0;
        {
            WorldLock lock(actor, false);
            for (const Bone& b : bones) {
                if (!lock.Holds(b)) continue;
                ++parts;
                const Vec seen = At3(b.node->m_worldTransform.pos), solid = Where(b).at;
                if (parts == 1) bone = seen, body = solid, middle = b.node->m_name;
                if (Distance(seen, solid) > apart) apart = Distance(seen, solid), worst = b.node->m_name;
                speed = (std::max)(speed, Speed(b));
            }
        }
        const bool near_ = (std::min)({Distance(player, ref), Distance(player, bone), Distance(player, body)}) < 300;
        const bool changed = Distance(ref, c.ref) > 5 || Distance(bone, c.bone) > 5 || Distance(body, c.body) > 5;
        if (now >= c.next && (age < 20 || changed || near_)) {
            c.next = now + (age >= 20 && near_ && !changed ? 2 : 1);
            c.ref = ref, c.bone = bone, c.body = body;
            if (Room())
                Log("T %08X '%s' %s, dead here %.0f s, race %08X, list %02X, life %u; reference %.1f %.1f %.1f; root %.1f %.1f %.1f; "
                    "'%s' seen %.1f %.1f %.1f, solid %.1f %.1f %.1f; seen and solid at most %.1f apart ('%s'), %u parts, speed %.0f; "
                    "player %.0f from reference, %.0f from seen, %.0f from solid; crosshair %s",
                    id, name ? name : "", owner, age, actor->race ? actor->race->formID : 0,
                    UInt32(list), LifeOf(actor), ref.x, ref.y, ref.z, root.x, root.y, root.z, middle, bone.x, bone.y, bone.z,
                    body.x, body.y, body.z, apart, worst, parts, speed, Distance(player, ref), Distance(player, bone),
                    Distance(player, body), crosshair == id ? "ON IT" : crosshair ? "on something else" : "on nothing");
        }
        if (c.nodes == 0 || (c.nodes == 1 && age >= 10)) ++c.nodes, Nodes(actor);
    }

    void After(const std::set<UInt32>& seen, double) {
        for (auto it = everybody.begin(); it != everybody.end();) {
            const UInt32 id = *it;
            if (seen.count(id)) {
                ++it;
                continue;
            }
            it = everybody.erase(it);
            corpses.erase(id);
            TESForm* form = LookupFormByID(id);
            Actor* actor = form && form->formType == kFormType_Character ? static_cast<Actor*>(form) : nullptr;
            if (actor && actor->GetNiNode() && actor->IsDead(1) && Room())
                Log("L %08X is in no process list any more, but its body is loaded (life %u)", id, LifeOf(actor));
        }
    }

    void News(const Message& m, const std::vector<Body>& dead, const std::vector<Body>& others) {
        if (!Room()) return;
        const Body* best = nullptr;
        bool alive = false;
        auto closer = [&](const Body& b) {
            return b.who.race == m.who.race && b.remote == (m.kind == Kind::Lies) && (m.who.Spawned() || b.who.id == m.who.id) &&
                   (!best || Distance(b.who.ref, m.who.ref) < Distance(best->who.ref, m.who.ref));
        };
        for (const Body& b : dead) if (closer(b)) best = &b;
        for (const Body& b : others) if (closer(b)) best = &b, alive = true;
        Log("M %s about %08X, race %08X, in %08X, reference %.1f %.1f %.1f, %u parts%s; closest here: %08X%s, reference %.1f off",
            m.kind == Kind::Lies ? "news" : "question", m.who.id, m.who.race, m.who.space, m.who.ref.x, m.who.ref.y, m.who.ref.z,
            UInt32(m.pose.size()), m.rests ? "" : ", still moving", best ? best->who.id : 0, alive ? " (not dead here)" : "",
            best ? Distance(best->who.ref, m.who.ref) : -1.f);
    }
} g_measuring;
