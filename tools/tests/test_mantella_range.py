"""Offline test of the Co-op Mantella Range mod: python -I tools/tests/test_mantella_range.py [folder with MO2]

Compiles the two scripts, reads the .pex files back and runs their instructions against a stand-in game: a player and
NPCs with distances, a clock, and a Mantella conversation that behaves as MantellaConversation.psc 0.14 does. The
stand-in is strict: a wrong type, a call on None or an unknown name fails the test. Then it checks the plugin.
If Mantella is installed there, it also compiles Mantella's own MantellaEffectScript.psc and compares the
instructions with the .pex Mantella ships. It can't show how the game measures distances: that takes the game.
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


class Conversation:
    """What MantellaConversation.psc does with these calls."""
    kind = "mantellaconversation"

    def __init__(self, game):
        self.game, self.repository, self.playerref = game, Repository(), Actor("Me", 0.0)
        self.running, self.people, self.ends = False, [], 0

    def start(self):
        self.running = True
        return True

    def isrunning(self):
        return self.running

    def startconversation(self, actors):
        self.addactorstoconversation(actors)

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

    def saved(self):
        """The server's reply after it wrote the summary."""
        self.running, self.people = False, []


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
            v is None or (isinstance(v, list) if low.endswith("[]") else low == "objectreference" and v.kind == "actor" or low == v.kind)
        assert ok, f"{v!r} stored as {t}"
        return v

    def run(self, name: str, *args):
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
            assert steps < 5000, f"{name} never ends"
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
                assert (a[0].lower(), a[1].lower()) == ("debug", "notification")
                self.game.said += give(papyrus.SIGNATURES["debug", "notification"], a[3:])
            elif op == "callmethod":
                obj, low = get(a[1]), a[0].lower()
                assert obj is not None, f"{name}: {a[0]} called on None"
                if obj is self and low in self.pex["states"][""]:
                    put(a[2], self.run(low, *map(get, a[3:])))
                    continue
                kind = self.pex["parent"] if obj is self else slot(a[1])[0]
                sig = papyrus.Function.signature(kind, low)
                put(a[2], self.game.method(obj, low, give(sig, a[3:])))
            else:
                raise AssertionError(f"the stand-in doesn't know {op}")


def compiled(name: str) -> dict:
    return papyrus.read_pex(papyrus.compile_script((mantella_range.SRC / f"{name}.psc").read_text(encoding="ascii")))


PEX = {name: compiled(name) for name in mantella_range.SCRIPTS}


class Game:
    def __init__(self):
        self.now, self.next_update, self.said = 0.0, None, []
        self.talk = Conversation(self)
        self.me = self.talk.playerref
        self.watch = Script(self, PEX["CoopMantellaRange"], {"Conversation": self.talk})
        self.spell = Script(self, PEX["MantellaEffectScript"], {"conversation": self.talk})
        self.watch.run("OnInit")
        self.wait(10)

    def method(self, obj, name, args):
        if obj is self.watch:
            assert name == "registerforsingleupdate"
            self.next_update = self.now + args[0]
            return None
        if isinstance(obj, Actor):
            if name == "getdistance":
                assert obj is self.me or args[0] is self.me, "only distances from the player are known here"
                return (obj.meters + args[0].meters) * M
            return {"is3dloaded": obj.loaded, "getdisplayname": obj.name}[name]
        return getattr(obj, name)(*args)

    def wait(self, seconds: float):
        end = self.now + seconds
        while self.next_update <= end:
            self.now, self.next_update = self.next_update, None
            self.watch.run("OnUpdate")
            assert self.next_update, "the script stopped updating itself"
        self.now = end

    def cast_on(self, npc):
        self.spell.run("OnEffectStart", npc, self.me)


def talking(*people) -> Game:
    g = Game()
    for p in people:
        g.cast_on(p)
    g.wait(5)
    assert g.talk.running and g.talk.people == [g.me, *people]
    g.said.clear()
    return g


def test_starts_only_near():
    g = Game()
    assert g.talk.repository.radiantdistance == 8.0, "Mantella's 20 m becomes 8 m"
    far = Actor("Lydia", 8.1)
    g.cast_on(far)
    assert not g.talk.running and not g.talk.people and g.said == ["Lydia is too far away to talk to."], g.said
    far.meters = 7.9
    g.cast_on(far)
    assert g.talk.running and g.talk.people == [g.me, far] and g.said[1:] == ["Starting conversation..."]
    other = Actor("Ysolda", 30.0)
    g.cast_on(other)
    assert other not in g.talk.people, "joining a conversation needs the same distance"
    other.meters = 3.0
    g.cast_on(other)
    assert other in g.talk.people and g.said[-1] == "Adding Ysolda to conversation..."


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
    assert g.talk.ends == 1 and len(g.said) == 1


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
    source = (scripts / "Source" / "MantellaEffectScript.psc").read_text()

    def calls(pex):   # temporaries are numbered differently
        def plain(a):
            return re.sub(r"^::temp\d+$", "temp", a.lower()) if isinstance(a, papyrus.Id) else a
        code = pex["states"][""]["oneffectstart"]["code"]
        return [[op, *map(plain, args)] for op, *args in code if op not in ("assign", "array_setelement")]
    assert calls(papyrus.read_pex(papyrus.compile_script(source))) == calls(papyrus.read_pex((scripts / "MantellaEffectScript.pex").read_bytes()))
    ours = papyrus.read_pex(papyrus.compile_script((mantella_range.SRC / "MantellaEffectScript.psc").read_text()))
    assert calls(ours)[-len(calls(papyrus.read_pex(papyrus.compile_script(source)))):] == calls(papyrus.read_pex(papyrus.compile_script(source))), "ours is theirs with the check in front"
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
