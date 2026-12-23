"""Offline test of the Co-op Mantella Range mod: python -I tools/tests/test_mantella_range.py [folder with MO2]

Compiles the scripts, reads the .pex files back and runs their instructions against a stand-in game: a player and
NPCs with distances, a clock, scripts that wait while others run, and a Mantella that behaves as MantellaConversation.psc,
MantellaListenerScript.psc and Mantella.exe 0.14 with proximity.py do. The stand-in is strict: a wrong type, a call on None or an unknown name fails the test. Then it checks the plugin.
If Mantella is installed there, it also compiles Mantella's own versions of the scripts we replace and compares the
instructions with the .pex files Mantella ships. It can't show how the game measures distances: that takes the game.
"""
from __future__ import annotations

import re
import sys
import tempfile
from pathlib import Path

TOOLS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOLS))
import mantella_range  # noqa: E402
import papyrus  # noqa: E402
from skylib import plugins  # noqa: E402

M = 71.021   # game units per meter
DEFAULTS = {"int": 0, "float": 0.0, "bool": False, "string": ""}


class Actor:
    kind = "actor"

    def __init__(self, name, meters=1.0):
        self.name, self.meters, self.loaded = name, meters, True   # meters from the player


class Repository:
    kind = "mantellarepository"
    radiantdistance = 20.0
    httpport = 4999


class Conversation:
    """What MantellaConversation.psc does with these calls."""
    kind = "mantellaconversation"

    def __init__(self, game):
        self.game, self.repository, self.playerref = game, Repository(), Actor("Me", 0.0)
        self.running, self.people, self.ends = False, [], 0
        self.saving, self.started = False, []   # Mantella.exe's side: writing the memories; the conversations it was asked for
        self.takes, self.stopped_at = 0.0, 0.0  # seconds that the quest takes to stop. Until then it neither runs nor starts

    def start(self):
        self.running = self.isstopped() or self.running
        return self.running

    def stop(self):
        self.running, self.stopped_at = False, self.game.now + self.takes

    def isrunning(self):
        return self.running

    def isstopped(self):
        return not self.running and self.game.now >= self.stopped_at

    def startconversation(self, actors):
        assert self.running and not self.people and not self.saving, "one at a time"
        self.addactorstoconversation(actors)
        self.started.append([a.name for a in actors if a is not self.playerref])

    def addactorstoconversation(self, actors):
        self.people += [a for a in actors if a not in self.people]

    def isplayerinconversation(self):
        return self.playerref in self.people

    def countactorsinconversation(self):
        return len(self.people)

    def getactorinconversationbyindex(self, i):
        return self.people[i] if 0 <= i < len(self.people) else None

    def removeactorsfromconversation(self, actors):
        for a in actors:
            self.people.remove(a)
            self.game.said.append(f"{a.name} left the conversation.")
        if len(self.people) < 2:
            self.endconversation()

    def endconversation(self):
        self.ends += 1
        self.saving = True

    def saved(self):
        """The server's reply after it wrote the summary."""
        self.saving = False
        self.cleanupconversation()

    def cleanupconversation(self):
        self.stop()
        self.people = []
        self.game.said.append("Conversation ended.")


class Script:
    """One script object of the game, run instruction by instruction."""

    def __init__(self, game, pex: dict, props: dict):
        self.game, self.pex, self.kind = game, pex, pex["name"].lower()
        self.vars = {n.lower(): [t, DEFAULTS.get(t.lower())] for n, t, _, _ in pex["vars"]}
        for name, value in props.items():
            self.vars[f"::{name.lower()}_var"][1] = value

    def check(self, t: str, v):
        low = t.lower()
        ok = type(v) is {"int": int, "float": float, "bool": bool, "string": str}[low] if low in DEFAULTS else \
            v is None or (isinstance(v, list) if low.endswith("[]") else low in ("form", "objectreference") and v.kind == "actor" or low == "form" and isinstance(v, Script) or low == "quest" and v.kind == "mantellaconversation" or low == v.kind)
        assert ok, f"{v!r} stored as {t}"
        return v

    def run(self, name: str, *args):
        """A generator: it yields the seconds that the script waits."""
        f = self.pex["states"][""][name.lower()]
        scope = {n.lower(): [t, self.check(t, v)] for (n, t), v in zip(f["params"], args, strict=True)}
        scope.update({n.lower(): [t, DEFAULTS.get(t.lower())] for n, t in f["locals"]})

        def slot(a):
            return scope.get(a.lower()) or self.vars[a.lower()]

        def get(a):
            return a if not isinstance(a, papyrus.Id) else self if a.lower() == "self" else slot(a)[1]

        def put(a, v):
            assert isinstance(a, papyrus.Id), f"result stored in the literal {a!r}"
            if slot(a)[0] != "None":
                slot(a)[1] = self.check(slot(a)[0], v)

        def give(sig, values):
            """The game skips a call when an object isn't of the very type asked for."""
            for (want, _), a in zip(sig[2] if sig else [], values):
                have = slot(a)[0] if isinstance(a, papyrus.Id) else type(a).__name__.replace("str", "string")
                assert have.lower() == want.lower(), f"{name}: {a} is a {have}, the game wants a {want}"
            return [get(a) for a in values]

        at, steps, code = 0, 0, f["code"]
        while at < len(code):
            op, *a = code[at]
            at, steps = at + 1, steps + 1
            assert steps < 50000, f"{name} never ends"
            if op in ("jmp", "jmpt", "jmpf"):
                if op == "jmp" or get(a[0]) is (op == "jmpt"):
                    at += a[-1] - 1
                    assert 0 <= at <= len(code), f"{name}: jump out of the function"
            elif op == "return":
                return get(a[0])
            elif op == "assign":
                put(a[0], get(a[1]))
            elif op == "cast":
                v, t = get(a[1]), slot(a[0])[0].lower()
                if isinstance(v, Script):   # the scripts' own types come after papyrus.PARENTS
                    assert t in ("bool", "form", "quest", v.kind)
                put(a[0], v not in (None, 0, 0.0, "", False) if t == "bool" else v)
            elif op == "not":
                put(a[0], not get(a[1]))
            elif op.startswith("cmp_") or op in ("iadd", "isub", "fmul", "strcat"):
                x, y = get(a[1]), get(a[2])
                assert type(x) is type(y) and (op[0] not in "if" or type(x) is {"i": int, "f": float}[op[0]]), f"{name}: {op} of {x!r} and {y!r}"
                put(a[0], {"cmp_eq": lambda: x == y, "cmp_lt": lambda: x < y, "cmp_lte": lambda: x <= y, "cmp_gt": lambda: x > y,
                           "iadd": lambda: x + y, "isub": lambda: x - y, "fmul": lambda: x * y, "strcat": lambda: x + y}[op]())
            elif op == "array_create":
                put(a[0], [None] * a[1])
            elif op == "array_setelement":
                assert 0 <= get(a[1]) < len(get(a[0]))
                get(a[0])[get(a[1])] = self.check(slot(a[0])[0][:-2], get(a[2]))
            elif op == "array_getelement":
                put(a[0], get(a[1])[get(a[2])])
            elif op == "propget":
                put(a[2], getattr(get(a[1]), a[0].lower()))
            elif op == "propset":
                assert hasattr(get(a[1]), a[0].lower())
                setattr(get(a[1]), a[0].lower(), get(a[2]))
            elif op == "callstatic":
                what = a[0].lower(), a[1].lower()
                values = give(papyrus.SIGNATURES[what], a[3:])
                if what == ("utility", "wait"):
                    yield values[0]
                else:
                    put(a[2], self.game.static(*what, values))
            elif op == "callmethod":
                obj, low = get(a[1]), a[0].lower()
                assert obj is not None, f"{name}: {a[0]} called on None"
                if obj is self and low in self.pex["states"][""]:
                    put(a[2], (yield from self.run(low, *map(get, a[3:]))))
                    continue
                kind = self.pex["parent"] if obj is self else slot(a[1])[0]
                sig = papyrus.Function.signature(kind, low)
                values = give(sig, a[3:])
                put(a[2], (yield from obj.run(low, *values)) if isinstance(obj, Script) and obj is not self else self.game.method(obj, low, values))
            else:
                raise AssertionError(f"the stand-in doesn't know {op}")


def compiled(name: str) -> dict:
    return papyrus.read_pex(papyrus.compile_script((mantella_range.SRC / f"{name}.psc").read_text(encoding="ascii")))


PEX = {name: compiled(name) for name in mantella_range.SCRIPTS}


class Game:
    def __init__(self):
        self.now, self.next_update, self.said = 0.0, None, []
        self.waiting = []   # scripts that wait: (until when, a number to keep them in order, the generator)
        self.number, self.dicts, self.listens, self.nearby, self.plugin, self.answers = 0, [None], None, [], True, True
        self.lag = 0.0   # seconds that Mantella's listener comes late: the game runs scripts when it has time for them
        self.talk = Conversation(self)
        self.me = self.talk.playerref
        self.watch = Script(self, PEX["CoopMantellaRange"], {"Conversation": self.talk})
        self.spell = Script(self, PEX["MantellaEffectScript"], {"conversation": self.talk})
        self.end_spell = Script(self, PEX["MantellaEndConversationScript"], {})
        self.remove_spell = Script(self, PEX["MantellaRemoveNpcEffect"], {"conversation": self.talk})
        self.go(self.watch.run("OnInit"))
        self.wait(10)

    def go(self, script):
        """Run a script until it waits or ends."""
        seconds = next(script, None)
        if seconds is not None:
            self.number += 1
            self.waiting.append((self.now + seconds, self.number, script))

    def static(self, kind, name, args):
        if (kind, name) == ("debug", "notification"):
            self.said += args
        elif (kind, name) == ("game", "getformfromfile"):
            assert args == [0x800, mantella_range.PLUGIN]
            return self.watch if self.plugin else None
        elif (kind, name) == ("quest", "getquest"):
            assert args == ["MantellaConversation"]
            return self.talk
        elif name == "createdictionary":
            self.dicts.append({})
            return len(self.dicts) - 1
        elif name == "setstring":
            self.dicts[args[0]][args[1]] = args[2]
            return True
        elif name == "getstring":
            return self.dicts[args[0]].get(args[1], args[2])
        elif name == "sendlocalhosthttprequest":
            assert args[1:] == [4999, "mantella", 0]
            assert self.dicts[args[0]] == {"mantella_request_type": "mantella_initialize", "coop_question": "saving?"}
            self.go(self.mantella())
        else:
            raise AssertionError(f"the stand-in doesn't know {kind}.{name}")
        return None

    def mantella(self):
        """proximity.py's answer to the question; a Mantella without it says only the first part."""
        yield 0.05
        self.dicts.append({"mantella_reply_type": "mantella_init_completed"})
        if self.answers:
            self.dicts[-1]["coop_saving"] = "yes" if self.talk.saving else "no"
        if self.listens:
            self.go(self.watch.run(self.listens, len(self.dicts) - 1))

    def listener(self):
        """OnSpellCast in MantellaListenerScript.psc: a second later, talk to whoever is near if nobody was hit."""
        yield 1.0 + self.lag
        if not self.talk.running:
            near = [n for n in self.nearby if n.meters <= self.talk.repository.radiantdistance]
            if near:
                self.said.append("Starting conversation...")
                self.talk.start()
                self.talk.startconversation([self.me, *near])

    def method(self, obj, name, args):
        if obj is self.watch:
            if name == "registerforsingleupdate":
                self.next_update = self.now + args[0]
            elif name == "registerformodevent":
                assert args[0] == "SKSE_HTTP_OnHttpReplyReceived" and args[1].lower() in self.watch.pex["states"][""]
                self.listens = args[1]
            else:
                assert (name, args) == ("unregisterformodevent", ["SKSE_HTTP_OnHttpReplyReceived"])
                self.listens = None
            return None
        if isinstance(obj, Actor):
            if name == "getdistance":
                assert obj is self.me or args[0] is self.me, "only distances from the player are known here"
                return (obj.meters + args[0].meters) * M
            return {"is3dloaded": obj.loaded, "getdisplayname": obj.name}[name]
        return getattr(obj, name)(*args)

    def wait(self, seconds: float):
        end = self.now + seconds
        while True:
            script = min(self.waiting, default=(end + 1, 0, None))
            if min(self.next_update, script[0]) > end:
                break
            if self.next_update <= script[0]:
                self.now, self.next_update = self.next_update, None
                self.go(self.watch.run("OnUpdate"))
                assert self.next_update, "the script stopped updating itself"
            else:
                self.waiting.remove(script)
                self.now = script[0]
                self.go(script[2])
        self.now = end

    def cast_on(self, npc, caster=None):
        """The spell hits npc (nobody: None). The game tells the listener about your own casts only."""
        if not caster:
            self.go(self.listener())
        if npc:
            self.go(self.spell.run("OnEffectStart", npc, caster or self.me))


def talking(*people) -> Game:
    g = Game()
    for p in people:
        g.cast_on(p)
        g.wait(1)
    g.wait(5)
    assert g.talk.running and g.talk.people == [g.me, *people]
    g.said.clear()
    return g


def test_starts_only_near():
    g = Game()
    assert g.talk.repository.radiantdistance == 8.0, "Mantella's 20 m becomes 8 m"
    far = Actor("Lydia", 8.1)
    g.cast_on(far)
    assert not g.talk.started and not g.talk.people and g.said == ["Lydia is too far away to talk to."], g.said
    far.meters = 7.9
    g.wait(5)
    g.cast_on(far)
    assert g.talk.running and g.talk.people == [g.me, far] and g.said[1:] == ["Starting conversation..."]
    other = Actor("Ysolda", 30.0)
    g.cast_on(other)
    g.wait(5)
    assert g.talk.people == [g.me, far], "joining a conversation needs the same distance"
    other.meters = 3.0
    g.cast_on(other)
    g.wait(1)
    assert other in g.talk.people and g.said[-1] == "Adding Ysolda to conversation..."
    assert g.talk.running and g.talk.started == [["Lydia"]]


def test_refused_cast_starts_nothing():
    far, near = Actor("Lydia", 30.0), Actor("Nazeem", 3.0)
    g = Game()
    g.nearby = [near]
    g.cast_on(None)
    g.wait(5)
    assert g.talk.started == [["Nazeem"]], "a cast that hits nobody still starts a group, as Mantella means it to"
    g = Game()
    g.nearby = [near]
    for _ in range(3):   # impatient
        g.cast_on(far)
        g.wait(0.7)
    g.wait(10)
    assert not g.talk.started and not g.talk.running and set(g.said) == {"Lydia is too far away to talk to."}, g.said
    g.cast_on(far)
    g.wait(1.5)
    g.cast_on(near)   # at once somebody who is near
    g.wait(20)
    assert g.talk.started == [["Nazeem"]] and g.talk.running and g.talk.people == [g.me, near]
    g.talk.endconversation()
    g.talk.saved()
    g.said.clear()
    g.cast_on(far)
    g.wait(0.5)
    g.talk.addactorstoconversation([g.me, near])   # through the dialogue menu, into a conversation that isn't one
    g.wait(5)
    assert not g.talk.running and not g.talk.people and g.said[-1] == "Conversation ended."


def test_refused_cast_on_a_slow_pc():
    far, near = Actor("Lydia", 30.0), Actor("Nazeem", 3.0)
    g = Game()
    g.nearby, g.lag = [near], 1.3
    g.cast_on(far)
    g.wait(3)
    assert not g.talk.started and not g.talk.running, "Mantella's own look around comes late, and still finds a conversation"
    g.lag = 0.0
    g.cast_on(None)   # three seconds after the refusal a cast at nobody works as ever
    g.wait(2)
    assert g.talk.started == [["Nazeem"]]


def test_refused_while_the_last_one_ends():
    far, near = Actor("Lydia", 30.0), Actor("Nazeem", 3.0)
    g = talking(near)
    g.nearby = [near]
    g.talk.endconversation()
    g.cast_on(far)
    g.wait(0.5)
    g.talk.saved()   # before Mantella looks for somebody near
    g.wait(5)
    assert g.talk.started == [["Nazeem"]] and not g.talk.running


def test_cast_while_saving():
    a, b, c = Actor("Lydia", 2.0), Actor("Ysolda", 2.0), Actor("Nazeem", 2.0)
    g = talking(a)
    g.talk.endconversation()
    g.cast_on(b)
    g.wait(3)
    assert g.said == ["One moment: the last conversation is still being saved."] and b not in g.talk.people
    g.cast_on(c)   # changed your mind
    g.wait(3)
    g.talk.saved()
    g.wait(3)
    assert g.talk.started == [["Lydia"], ["Nazeem"]] and g.talk.people == [g.me, c]
    assert g.said[1:] == ["Conversation ended.", "Starting conversation..."] and not g.listens
    g.talk.endconversation()
    g.said.clear()
    g.cast_on(a)
    g.wait(60)   # a very slow PC
    assert g.said[1:] == ["Still saving the last conversation. Try again in a moment."] and len(g.talk.started) == 2
    g.talk.saved()
    g.cast_on(a)
    g.wait(3)
    assert g.talk.started[2:] == [["Lydia"]]
    g.talk.endconversation()
    g.cast_on(b)
    g.wait(3)
    b.meters = 30.0   # they walked on while you waited
    g.talk.saved()
    g.wait(3)
    assert len(g.talk.started) == 3 and g.said[-1] == "Ysolda is too far away to talk to."
    b.meters = 2.0
    g = talking(a)
    g.talk.takes = 0.35   # the quest doesn't run any more, but it can't start again yet
    g.talk.endconversation()
    g.cast_on(b)
    g.wait(3)
    g.talk.saved()
    g.wait(3)
    assert g.talk.started == [["Lydia"], ["Ysolda"]] and g.talk.running and g.talk.people == [g.me, b]
    g.talk.takes = 60.0   # nor within the 30 seconds that the cast waits
    g.talk.endconversation()
    g.cast_on(a)
    g.wait(3)
    g.talk.saved()
    g.wait(40)
    assert len(g.talk.started) == 2 and g.said[-1] == "Still saving the last conversation. Try again in a moment."


def test_mantella_without_the_fix():
    a, b = Actor("Lydia", 2.0), Actor("Ysolda", 2.0)
    g = talking(a)
    g.answers = False
    g.cast_on(b)
    g.wait(3)
    assert g.talk.people == [g.me, a, b]
    g.plugin = False   # switched off in Mod Organizer
    g.cast_on(b)
    assert "Turn it on in Mod Organizer" in g.said[-1]


def test_the_other_players_spell():
    npc, friend = Actor("Lydia", 2.0), Actor("Friend", 1.0)
    g = Game()
    g.cast_on(npc, friend)
    npc.meters = 40.0
    g.cast_on(npc, friend)
    g.wait(5)
    assert not g.talk.started and not g.said, "Skyrim Together repeats it on this PC, but it is theirs"


def test_end_and_remove_spells():
    a, b, friend = Actor("Lydia", 2.0), Actor("Ysolda", 2.0), Actor("Friend", 1.0)
    g = talking(a, b)
    g.go(g.end_spell.run("OnEffectStart", friend, friend))   # they cast it on themselves
    g.go(g.remove_spell.run("OnEffectStart", a, friend))
    g.wait(5)
    assert g.talk.people == [g.me, a, b] and not g.talk.ends and not g.said, "the other player's spells are for their conversation"
    g.go(g.remove_spell.run("OnEffectStart", a, g.me))
    assert g.talk.people == [g.me, b] and not g.talk.ends and g.said == ["Lydia left the conversation."]
    g.go(g.end_spell.run("OnEffectStart", g.me, g.me))
    assert g.talk.ends == 1
    g.talk.saved()
    g.go(g.end_spell.run("OnEffectStart", g.me, g.me))   # nothing to end
    g.go(g.remove_spell.run("OnEffectStart", a, g.me))
    assert g.talk.ends == 1 and not g.talk.running


def test_ends_when_you_walk_away():
    npc = Actor("Lydia", 2.0)
    g = talking(npc)
    g.wait(3600)
    assert g.talk.ends == 0 and not g.said, "standing near never ends it"
    npc.meters = 11.9
    g.wait(600)
    assert g.talk.ends == 0, "a few steps back are fine"
    npc.meters = 12.1
    g.wait(2.9)
    npc.meters = 5.0   # and back in time
    g.wait(1)
    npc.meters = 12.1
    g.wait(2.9)
    assert g.talk.ends == 0
    g.wait(2)
    assert g.talk.ends == 1 and g.said == ["You walked away from the conversation."], g.said
    g.wait(120)   # a slow PC is still writing the summary
    assert g.talk.ends == 1, "asked once"
    g.talk.saved()
    g.wait(30)
    assert g.talk.ends == 1 and len(g.said) == 2


def test_next_conversation_is_watched_too():
    a, b = Actor("Lydia", 2.0), Actor("Ysolda", 40.0)
    g = talking(a)
    a.meters, b.meters = 40.0, 2.0
    g.wait(6)
    assert g.talk.ends == 1
    g.talk.saved()
    g.cast_on(b)   # at once, before the script has seen that the first one is over
    g.wait(5)
    b.meters = 40.0
    g.wait(6)
    assert g.talk.ends == 2


def test_other_place():
    npc = Actor("Lydia", 2.0)
    g = talking(npc)
    npc.loaded = False   # you went through a door, or fast travelled; the distance is then worth nothing
    g.wait(3)
    npc.loaded = True    # a follower comes after you
    g.wait(60)
    assert g.talk.ends == 0
    npc.loaded = False
    g.wait(5)
    assert g.talk.ends == 1


def test_group():
    near, far, farther = Actor("Lydia", 2.0), Actor("Ysolda", 3.0), Actor("Nazeem", 4.0)
    g = talking(near, far, farther)
    far.meters = farther.meters = 25.0
    g.wait(8)
    assert g.talk.people == [g.me, near] and g.talk.ends == 0
    assert sorted(g.said) == ["Nazeem left the conversation.", "Ysolda left the conversation."], g.said
    near.meters = 25.0
    g.wait(6)
    assert g.talk.ends == 1
    g = talking(near := Actor("Lydia"), far := Actor("Ysolda"))
    near.meters = far.meters = 25.0
    g.wait(8)
    assert g.talk.ends == 1 and g.said == ["You walked away from the conversation."], "all at once is one end, not a farewell each"


def test_your_own_distance():
    npc = Actor("Lydia", 14.0)
    g = Game()
    g.talk.repository.radiantdistance = 15.0   # set in Mantella's menu
    g.wait(5)
    assert g.talk.repository.radiantdistance == 15.0
    g.cast_on(npc)
    npc.meters = 22.0
    g.wait(60)
    assert g.talk.running and g.talk.ends == 0
    npc.meters = 23.0
    g.wait(6)
    assert g.talk.ends == 1


def test_someone_else_ended_it():
    npc = Actor("Lydia", 2.0)
    g = talking(npc)
    g.talk.removeactorsfromconversation([npc])   # "Goodbye" in the dialogue menu; Mantella is still saving
    g.wait(60)
    assert g.talk.ends == 1 and "You walked away from the conversation." not in g.said


def test_compiler_matches_mantella():
    """Mantella's own source, compiled here, has the same instructions as Mantella's own .pex."""
    install = Path(sys.argv[1]) if len(sys.argv) > 1 else mantella_range.PROJECT
    scripts = install / "MO2" / "mods" / "Mantella" / "Scripts"
    if not (scripts / "MantellaEffectScript.pex").is_file():
        return "skipped, Mantella isn't installed here"
    mantella_range.check_mantella(install)

    def calls(pex):
        """Temporaries are numbered differently, names and strings share one spelling in a .pex, and the official compiler
        ends every If with a jump to the next instruction."""
        def plain(a):
            return re.sub(r"^::temp\d+$", "temp", a.lower()) if isinstance(a, str) else a
        code = pex["states"][""]["oneffectstart"]["code"]
        kept = [op not in ("assign", "array_setelement") and [op, *a] != ["jmp", 1] for op, *a in code]
        out = []
        for at, (op, *args) in enumerate(code):
            if op in ("jmp", "jmpt", "jmpf"):
                args[-1] = sum(kept[:at + args[-1]])   # where it goes, not how far
            if kept[at]:
                out.append([op, *map(plain, args)])
        return out
    for name in mantella_range.MANTELLA_SCRIPTS:
        source = (scripts / "Source" / f"{name}.psc").read_text()
        assert calls(papyrus.read_pex(papyrus.compile_script(source))) == calls(papyrus.read_pex((scripts / f"{name}.pex").read_bytes())), name
    return None


def test_compiler_refuses_unknown_properties():
    head = "Scriptname X extends Quest\nMantellaConversation Property C Auto\nEvent OnInit()\n"
    for bad in ("C.repository.nothing = 1.0", "C.repository.radiantDistance = \"x\"", "Int n = C.missing", "If C < C\nEndIf"):
        try:
            papyrus.compile_script(f"{head}{bad}\nEndEvent\n")
        except papyrus.PapyrusError as e:
            assert "line 4" in str(e), e
        else:
            raise AssertionError(f"compiled {bad!r}")


def test_plugin():
    with tempfile.TemporaryDirectory() as tmp:
        a, b = Path(tmp) / "a", Path(tmp) / "b"
        assert mantella_range.build(a) == mantella_range.build(b), "two builds differ"
        info = plugins.read_plugin(a / mantella_range.PLUGIN, walk_forms=True)
        assert info.is_light and info.masters == ["Skyrim.esm", "Mantella.esp"] and info.new_form_ids == [0x800], info
        assert not plugins.light_plugin_problems(info)
        data = (a / mantella_range.PLUGIN).read_bytes()
    assert b"INDX" not in data, "a stage would make Skyrim Together sync the quest"
    assert data.count(b"QUST") == 2 and b"\x0c\x00Conversation\x01\x01\x00\x00\xff\xff\x1a\xd4\x03\x01" in data


if __name__ == "__main__":
    for test, run in list(globals().items()):
        if test.startswith("test_"):
            note = run()
            print("ok  ", test, f"({note})" if note else "")
