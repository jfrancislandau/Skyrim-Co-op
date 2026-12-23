"""Compile a small Papyrus script to .pex without the Creation Kit, read .pex files back, and add calls to one.

Used by friend_compass.py, and by helgen_hud_fix.py (append_edits). The compiler knows only the Papyrus the compass
script uses and stops on anything else: auto properties, script variables, functions and events, If/While, arrays,
calls, `as`, and the calls listed in SIGNATURES (checked against the .psc files that SKSE, powerofthree's Papyrus Extender and Skyrim Together ship).
The output follows the official compiler's conventions and holds no time, user or PC name, so it is deterministic.
"""
from __future__ import annotations

import re
import struct

# (type, function): (static?, return type, [(parameter type, default or None)])
SIGNATURES = {
    ("game", "getformex"): (True, "Form", [("Int", None)]),
    ("utility", "getcurrentrealtime"): (True, "Float", []),
    ("po3_sksefunctions", "getactorsbyprocessinglevel"): (True, "Actor[]", [("Int", None)]),
    ("po3_sksefunctions", "setobjectivetext"): (True, "None", [("Quest", None), ("String", None), ("Int", None)]),
    ("skyrimtogetherutils", "isremoteplayer"): (True, "Bool", [("Actor", None)]),
    ("form", "getformid"): (False, "Int", []),
    ("form", "registerforsingleupdate"): (False, "None", [("Float", None)]),
    ("objectreference", "getdisplayname"): (False, "String", []),
    ("objectreference", "isdeleted"): (False, "Bool", []),
    ("objectreference", "moveto"): (False, "None", [("ObjectReference", None), ("Float", 0.0), ("Float", 0.0), ("Float", 0.0), ("Bool", True)]),
    ("globalvariable", "getvalue"): (False, "Float", []),
    ("quest", "isobjectivedisplayed"): (False, "Bool", [("Int", None)]),
    ("quest", "setobjectivedisplayed"): (False, "None", [("Int", None), ("Bool", True), ("Bool", False)]),
    ("quest", "setactive"): (False, "None", [("Bool", True)]),
}
PARENTS = {"actor": "objectreference", "objectreference": "form", "quest": "form", "globalvariable": "form"}
EVENTS = {"oninit", "onupdate"}

OPS = ["nop", "iadd", "fadd", "isub", "fsub", "imul", "fmul", "idiv", "fdiv", "imod", "not", "ineg", "fneg", "assign",
       "cast", "cmp_eq", "cmp_lt", "cmp_lte", "cmp_gt", "cmp_gte", "jmp", "jmpt", "jmpf", "callmethod", "callparent",
       "callstatic", "return", "strcat", "propget", "propset", "array_create", "array_length", "array_getelement",
       "array_setelement", "array_findelement", "array_rfindelement"]
ARGS = [0, 3, 3, 3, 3, 3, 3, 3, 3, 3, 2, 2, 2, 2, 2, 3, 3, 3, 3, 3, 1, 2, 2, 3, 2, 3, 1, 3, 3, 3, 2, 2, 3, 3, 4, 4]
CALLS = {"callmethod", "callparent", "callstatic"}


class PapyrusError(Exception):
    pass


class Id(str):
    """An identifier operand (a plain str is a string literal)."""


# ---------------------------------------------------------------- source to syntax tree
TOKEN = re.compile(r'\s*(?:(?P<num>\d+\.\d+|\d+)|(?P<str>"[^"\\]*")|(?P<id>[A-Za-z_]\w*)|(?P<op>&&|\|\||[<>=!]=|\+=|-=|[-+*%<>=!()\[\],.]))')
BINARY = [{"||"}, {"&&"}, {"==", "!=", "<", "<=", ">", ">="}, {"+", "-"}, {"*", "%"}]


class Line:
    def __init__(self, no: int, text: str):
        self.no, self.toks, self.i, pos = no, [], 0, 0
        while text[pos:].strip():
            m = TOKEN.match(text, pos)
            if not m:
                raise PapyrusError(f"line {no}: can't read {text[pos:].strip()!r}")
            self.toks.append((m.lastgroup, m.group(m.lastgroup)))
            pos = m.end()

    def fail(self, why: str):
        raise PapyrusError(f"line {self.no}: {why}")

    def peek(self, k: int = 0) -> str:
        return self.toks[self.i + k][1].lower() if self.i + k < len(self.toks) else ""

    def kind(self, k: int = 0) -> str:
        return self.toks[self.i + k][0] if self.i + k < len(self.toks) else ""

    def next(self) -> str:
        if self.i >= len(self.toks):
            self.fail("the line ends too early")
        self.i += 1
        return self.toks[self.i - 1][1]

    def take(self, text: str) -> bool:
        if self.peek() == text:
            self.i += 1
            return True
        return False

    def expect(self, text: str):
        if not self.take(text):
            self.fail(f"expected {text!r}, found {self.peek()!r}")

    def end(self):
        if self.i < len(self.toks):
            self.fail(f"unexpected {self.peek()!r}")

    def type(self) -> str:
        t = self.next()
        if self.peek() == "[" and self.peek(1) == "]":
            self.i += 2
            t += "[]"
        return t

    def is_declaration(self) -> bool:
        return self.kind() == "id" and (self.kind(1) == "id" and self.peek(1) != "as" or
                                        self.peek(1) == "[" and self.peek(2) == "]" and self.kind(3) == "id")

    def expr(self, level: int = 0):
        if level == len(BINARY):
            return self.unary()
        left = self.expr(level + 1)
        while self.peek() in BINARY[level] and self.kind() == "op":
            left = ("bin", self.next(), left, self.expr(level + 1))
        return left

    def unary(self):
        if self.take("!"):
            return ("not", self.unary())
        if self.take("-"):
            if self.kind() != "num":
                self.fail("- works only on a number here")
            return ("lit", -self.number())
        e = self.postfix()
        while self.take("as"):
            e = ("as", e, self.type())
        return e

    def number(self):
        n = self.next()
        return float(n) if "." in n else int(n)

    def postfix(self):
        k = self.kind()
        if k == "num":
            e = ("lit", self.number())
        elif k == "str":
            e = ("lit", self.next()[1:-1])
        elif self.take("("):
            e = self.expr()
            self.expect(")")
        elif k == "id":
            name = self.next()
            low = name.lower()
            if low in ("true", "false"):
                e = ("lit", low == "true")
            elif low == "none":
                e = ("lit", None)
            elif low == "new":
                t = self.next()
                self.expect("[")
                e = ("new", t, self.number())
                self.expect("]")
            elif self.peek() == "(":
                e = ("call", None, name, self.args())
            else:
                e = ("name", name)
        else:
            self.fail(f"unexpected {self.peek()!r}")
        while True:
            if self.take("."):
                name = self.next()
                e = ("call", e, name, self.args()) if self.peek() == "(" else ("member", e, name)
            elif self.take("["):
                e = ("index", e, self.expr())
                self.expect("]")
            else:
                return e

    def args(self) -> list:
        self.expect("(")
        out = []
        while not self.take(")"):
            if out:
                self.expect(",")
            out.append(self.expr())
        return out


def parse(source: str) -> dict:
    lines = [Line(n, re.sub(r";.*", "", t)) for n, t in enumerate(source.splitlines(), 1)]
    lines = [ln for ln in lines if ln.toks]
    head = lines.pop(0)
    head.expect("scriptname")
    script = {"name": head.next(), "parent": None, "props": [], "vars": [], "funcs": []}
    head.expect("extends")
    script["parent"] = head.next()
    head.end()

    def block(ends: set[str]) -> tuple[list, Line]:
        body = []
        while lines:
            ln = lines.pop(0)
            if ln.peek() in ends:
                return body, ln
            body.append(statement(ln))
        raise PapyrusError(f"missing {' or '.join(sorted(ends))} at the end of the file")

    def statement(ln: Line):
        if ln.take("if"):
            arms, cond = [], ln.expr()
            ln.end()
            while True:
                body, stop = block({"elseif", "else", "endif"})
                arms.append((cond, body))
                word = stop.next().lower()
                if word == "endif":
                    stop.end()
                    return ("if", ln, arms)
                cond = stop.expr() if word == "elseif" else None
                stop.end()
        if ln.take("while"):
            cond = ln.expr()
            ln.end()
            body, _ = block({"endwhile"})
            return ("while", ln, cond, body)
        if ln.take("return"):
            value = ln.expr() if ln.i < len(ln.toks) else None
            ln.end()
            return ("return", ln, value)
        if ln.is_declaration():
            t, name = ln.type(), ln.next()
            value = ln.expr() if ln.take("=") else None
            ln.end()
            return ("var", ln, t, name, value)
        target = ln.expr()
        for op in ("=", "+=", "-="):
            if ln.take(op):
                value = ln.expr()
                ln.end()
                return ("set", ln, target, value if op == "=" else ("bin", op[0], target, value))
        ln.end()
        if target[0] != "call":
            ln.fail("this line does nothing")
        return ("do", ln, target)

    while lines:
        ln = lines.pop(0)
        kind = ln.peek() if ln.peek() in ("event", "function") else ""
        if kind:
            ln.next()
            name, params = ln.next(), []
            ln.expect("(")
            while not ln.take(")"):
                if params:
                    ln.expect(",")
                params.append((ln.type(), ln.next()))
            ln.end()
            if kind == "event" and name.lower() not in EVENTS:
                ln.fail(f"unknown event {name}")
            body, _ = block({"end" + kind})
            script["funcs"].append((name, params, body))
            continue
        t = ln.type()
        if ln.take("property"):
            script["props"].append((t, ln.next()))
            ln.expect("auto")
        else:
            script["vars"].append((t, ln.next()))
        ln.end()
    return script


# ---------------------------------------------------------------- syntax tree to instructions
def is_object(t: str) -> bool:
    return not t.endswith("[]") and t.lower() not in ("int", "float", "bool", "string", "none")


def is_a(t: str, wanted: str) -> bool:
    t = t.lower()
    while t:
        if t == wanted.lower():
            return True
        t = PARENTS.get(t, "")
    return False


class Function:
    def __init__(self, script: dict, name: str, params: list, body: list):
        self.script, self.name, self.params = script, name, params
        self.code: list[list] = []
        self.locals: list[tuple[str, str]] = []
        self.free: dict[str, list[str]] = {}
        self.temps = 0
        self.line = None
        self.scope = {n.lower(): (Id(n), t) for t, n in script["vars"]}
        self.scope.update({n.lower(): (Id(f"::{n}_var"), t) for t, n in script["props"]})
        self.scope.update({n.lower(): (Id(n), t) for t, n in params})
        self.scope["self"] = (Id("self"), script["name"])
        self.block(body)

    def fail(self, why: str):
        raise PapyrusError(f"line {self.line.no}: {why}")

    def emit(self, op: str, *args) -> int:
        self.code.append([op, *args])
        return len(self.code) - 1

    def temp(self, t: str) -> Id:
        """A fresh temporary. They are never reused, so no value can be overwritten while it is still needed."""
        if t == "None":
            if ("::NoneVar", "None") not in self.locals:
                self.locals.append(("::NoneVar", "None"))
            return Id("::NoneVar")
        name = f"::temp{self.temps}"
        self.temps += 1
        self.locals.append((name, t))
        return Id(name)

    def land(self, at: int):
        self.code[at][-1] = len(self.code) - at

    def block(self, body: list):
        for st in body:
            self.line = st[1]
            getattr(self, "do_" + st[0])(*st[2:])

    def do_var(self, t, name, value):
        if name.lower() in self.scope:
            self.fail(f"{name} is already declared")
        self.locals.append((name, t))
        self.scope[name.lower()] = (Id(name), t)
        # Papyrus sets a declared variable on every pass, also without a value
        empty = ("lit", {"int": 0, "float": 0.0, "bool": False, "string": ""}.get(t.lower()))
        self.emit("assign", Id(name), self.to(value or empty, t))

    def do_set(self, target, value):
        if target[0] == "name":
            var, t = self.lookup(target[1])
            self.emit("assign", var, self.to(value, t))
        elif target[0] == "index":
            arr, t = self.expr(target[1])
            i = self.to(target[2], "Int")
            self.emit("array_setelement", arr, i, self.to(value, t[:-2]))
        else:
            self.fail("can't assign to this")

    def do_do(self, call):
        self.expr(call)

    def do_return(self, value):
        if value is not None:
            self.fail("functions here return nothing")
        self.emit("return", None)

    def do_if(self, arms):
        ends = []
        for i, (cond, body) in enumerate(arms):
            skip = self.emit("jmpf", self.to(cond, "Bool"), 0) if cond is not None else None
            self.block(body)
            if i < len(arms) - 1:
                ends.append(self.emit("jmp", 0))
            if skip is not None:
                self.land(skip)
        for e in ends:
            self.land(e)

    def do_while(self, cond, body):
        top = len(self.code)
        skip = self.emit("jmpf", self.to(cond, "Bool"), 0)
        self.block(body)
        self.emit("jmp", top - len(self.code))
        self.land(skip)

    def lookup(self, name: str):
        if name.lower() not in self.scope:
            self.fail(f"unknown name {name}")
        return self.scope[name.lower()]

    def to(self, e, wanted: str):
        """The value of e as the wanted type, cast when Papyrus would."""
        v, t = self.expr(e)
        if t.lower() == wanted.lower():
            return v
        # An Actor given where an ObjectReference is needed is cast too: without that, the game skips the whole call.
        parent = is_object(t) and is_object(wanted) and (is_a(t, wanted) or self.own(t, wanted))
        if parent or t == "None" and is_object(wanted) or wanted == "Bool" or (t, wanted) in (("Int", "Float"), ("Int", "String"), ("Float", "String")):
            out = self.temp(wanted)
            self.emit("cast", out, v)
            return out
        self.fail(f"{t} given where {wanted} is needed")

    def own(self, t: str, wanted: str) -> bool:
        return t == self.script["name"] and is_a(self.script["parent"], wanted)

    def expr(self, e) -> tuple:
        return getattr(self, "ex_" + e[0])(*e[1:])

    def ex_lit(self, v):
        t = "None" if v is None else {bool: "Bool", int: "Int", float: "Float", str: "String"}[type(v)]
        return v, t

    def ex_name(self, name):
        return self.lookup(name)

    def ex_new(self, t, size):
        out = self.temp(t + "[]")
        self.emit("array_create", out, size)
        return out, t + "[]"

    def ex_not(self, e):
        v = self.to(e, "Bool")
        out = self.temp("Bool")
        self.emit("not", out, v)
        return out, "Bool"

    def ex_as(self, e, t):
        v, _ = self.expr(e)
        out = self.temp(t)
        self.emit("cast", out, v)
        return out, t

    def ex_index(self, arr, i):
        a, t = self.expr(arr)
        i = self.to(i, "Int")
        out = self.temp(t[:-2])
        self.emit("array_getelement", out, a, i)
        return out, t[:-2]

    def ex_member(self, obj, name):
        a, t = self.expr(obj)
        if not t.endswith("[]") or name.lower() != "length":
            self.fail(f"only .Length of an array is supported, not .{name}")
        out = self.temp("Int")
        self.emit("array_length", out, a)
        return out, "Int"

    def ex_bin(self, op, left, right):
        if op in ("&&", "||"):
            out = self.temp("Bool")
            self.emit("cast", out, self.to(left, "Bool"))
            skip = self.emit("jmpf" if op == "&&" else "jmpt", out, 0)
            self.emit("cast", out, self.to(right, "Bool"))
            self.land(skip)
            return out, "Bool"
        lt, rt = self.type_of(left), self.type_of(right)
        t = "String" if op == "+" and "String" in (lt, rt) else "Float" if "Float" in (lt, rt) else lt
        if op != "+" and "String" in (lt, rt) and lt != rt or t not in ("Int", "Float", "String"):
            self.fail(f"can't use {op} on {lt} and {rt}")
        a = self.to(left, t)
        b = self.to(right, t)
        if op in ("==", "!=", "<", "<=", ">", ">="):
            out = self.temp("Bool")
            self.emit({"==": "cmp_eq", "!=": "cmp_eq", "<": "cmp_lt", "<=": "cmp_lte", ">": "cmp_gt", ">=": "cmp_gte"}[op], out, a, b)
            if op == "!=":
                self.emit("not", out, out)
            return out, "Bool"
        ops = {"Int": {"+": "iadd", "-": "isub", "*": "imul", "%": "imod"}, "Float": {"+": "fadd", "-": "fsub", "*": "fmul"}, "String": {"+": "strcat"}}[t]
        if op not in ops:
            self.fail(f"can't use {op} on {t}")
        out = self.temp(t)
        self.emit(ops[op], out, a, b)
        return out, t

    def type_of(self, e) -> str:
        """The type of e, without keeping the instructions it takes."""
        saved = (list(self.code), list(self.locals), self.temps)
        t = self.expr(e)[1]
        self.code, self.locals, self.temps = saved
        return t

    def ex_call(self, obj, name, args):
        low = name.lower()
        if obj is None:
            own = {n.lower(): p for n, p, _ in self.script["funcs"]}
            if low in own:
                sig, target = (False, "None", [(t, None) for t, _ in own[low]]), Id("self")
            else:
                sig, target = self.signature(self.script["parent"], low), Id("self")
        elif obj[0] == "name" and obj[1].lower() not in self.scope:
            sig, target = SIGNATURES.get((obj[1].lower(), low)), Id(obj[1])
            if sig and not sig[0]:
                self.fail(f"{name} needs an object")
        else:
            target, t = self.expr(obj)
            if t.endswith("[]"):
                if low != "find" or len(args) != 1:
                    self.fail(f"only .Find(value) of an array is supported, not .{name}")
                v = self.to(args[0], t[:-2])
                out = self.temp("Int")
                self.emit("array_findelement", target, out, v, 0)
                return out, "Int"
            sig = self.signature(t, low)
        if not sig:
            self.fail(f"unknown function {name}: add it to SIGNATURES")
        static, ret, params = sig
        if len(args) > len(params) or any(d is None for _, d in params[len(args):]):
            self.fail(f"wrong number of arguments for {name}")
        values = [self.to(a, t) for a, (t, _) in zip(args, params)] + [d for _, d in params[len(args):]]
        out = self.temp(ret)
        if static:
            self.emit("callstatic", target, Id(name), out, *values)
        else:
            self.emit("callmethod", Id(name), target, out, *values)
        return out, ret

    @staticmethod
    def signature(t: str, low: str):
        t = t.lower()
        while t:
            sig = SIGNATURES.get((t, low))
            if sig and not sig[0]:
                return sig
            t = PARENTS.get(t, "")
        return None


# ---------------------------------------------------------------- the .pex file
def compile_script(source: str) -> bytes:
    script = parse(source)
    strings: dict[str, int] = {}

    def s(text: str) -> bytes:
        return struct.pack(">H", strings.setdefault(text, len(strings)))

    def value(v) -> bytes:
        if v is None:
            return b"\0"
        if isinstance(v, bool):
            return struct.pack(">BB", 5, v)
        if isinstance(v, int):
            return struct.pack(">Bi", 3, v)
        if isinstance(v, float):
            return struct.pack(">Bf", 4, v)
        return struct.pack(">B", 1 if isinstance(v, Id) else 2) + s(str(v))

    def function(ret: str, params: list, local: list, code: list) -> bytes:
        out = s(ret) + s("") + struct.pack(">IB", 0, 0)
        out += struct.pack(">H", len(params)) + b"".join(s(n) + s(t) for t, n in params)
        out += struct.pack(">H", len(local)) + b"".join(s(n) + s(t) for n, t in local)
        out += struct.pack(">H", len(code))
        for op, *args in code:
            out += struct.pack(">B", OPS.index(op))
            if op in CALLS:
                out += b"".join(value(a) for a in args[:3]) + value(len(args) - 3) + b"".join(value(a) for a in args[3:])
            else:
                if len(args) != ARGS[OPS.index(op)]:
                    raise PapyrusError(f"{op} with {len(args)} operands")
                out += b"".join(value(a) for a in args)
        return out

    none = ("::NoneVar", "None")
    funcs = [("GetState", function("String", [], [], [["return", Id("::State")]])),
             ("GotoState", function("None", [("String", "newState")], [none], [
                 ["callmethod", Id("onEndState"), Id("self"), Id("::NoneVar")],
                 ["assign", Id("::State"), Id("newState")],
                 ["callmethod", Id("onBeginState"), Id("self"), Id("::NoneVar")]]))]
    for name, params, body in script["funcs"]:
        f = Function(script, name, params, body)
        funcs.append((name, function("None", params, f.locals, f.code)))

    variables = [(n, t) for t, n in script["vars"]] + [(f"::{n}_var", t) for t, n in script["props"]]
    obj = s(script["parent"]) + s("") + struct.pack(">I", 0) + s("")
    obj += struct.pack(">H", len(variables)) + b"".join(s(n) + s(t) + struct.pack(">I", 0) + value(None) for n, t in variables)
    obj += struct.pack(">H", len(script["props"]))
    obj += b"".join(s(n) + s(t) + s("") + struct.pack(">IB", 0, 7) + s(f"::{n}_var") for t, n in script["props"])
    obj += struct.pack(">H", 1) + s("") + struct.pack(">H", len(funcs)) + b"".join(s(n) + f for n, f in funcs)

    flags = struct.pack(">H", 2) + s("hidden") + b"\0" + s("conditional") + b"\1"
    body = b"\0" + flags + struct.pack(">H", 1) + s(script["name"]) + struct.pack(">I", len(obj) + 4) + obj

    def text(t: str) -> bytes:
        b = t.encode("ascii")
        return struct.pack(">H", len(b)) + b

    head = struct.pack(">IBBHQ", 0xFA57C0DE, 3, 2, 1, 0) + text(script["name"] + ".psc") + text("") + text("")
    return head + struct.pack(">H", len(strings)) + b"".join(text(t) for t in strings) + body


def read_pex(data: bytes) -> dict:
    """Name, parent, variables, properties and functions of a .pex file; checks that every byte is accounted for.
    "at" holds the offsets append_edits needs: the script's size, and each function's debug lines and instructions."""
    pos, at = 0, {"debug": {}, "code": {}}

    def u(fmt: str):
        nonlocal pos
        v = struct.unpack_from(">" + fmt, data, pos)[0]
        pos += struct.calcsize(">" + fmt)
        return v

    def text() -> str:
        nonlocal pos
        n = u("H")
        pos += n
        return data[pos - n:pos].decode("latin1")

    if u("I") != 0xFA57C0DE:
        raise PapyrusError("not a .pex file")
    u("I"), u("Q"), text(), text(), text()
    table = [text() for _ in range(u("H"))]

    def s() -> str:
        return table[u("H")]

    def value():
        t = u("B")
        return None if t == 0 else Id(s()) if t == 1 else s() if t == 2 else u("i") if t == 3 else u("f") if t == 4 else bool(u("B"))

    def function() -> dict:
        f = {"returns": s()}
        s(), u("I")
        f["flags"] = u("B")
        f["params"] = [(s(), s()) for _ in range(u("H"))]
        f["locals"] = [(s(), s()) for _ in range(u("H"))]
        f["code"], start = [], pos
        for _ in range(u("H")):
            op = u("B")
            args = [value() for _ in range(ARGS[op])]
            if OPS[op] in CALLS:
                args += [value() for _ in range(value())]
            f["code"].append([OPS[op], *args])
        f["at"] = (start, pos)
        return f

    if u("B"):   # debug info
        u("Q")
        for _ in range(u("H")):
            key = s().lower(), s().lower(), s().lower(), u("B")
            at["debug"][key] = pos
            for _ in range(u("H")):
                u("H")
    for _ in range(u("H")):
        s(), u("B")
    if u("H") != 1:
        raise PapyrusError("more than one script in the file")
    out = {"name": s(), "at": at, "strings": table}
    at["size"] = pos
    size, start = u("I"), pos
    out["parent"] = s()
    s(), u("I"), s()
    out["vars"] = [(s(), s(), u("I"), value()) for _ in range(u("H"))]
    out["props"] = []
    for _ in range(u("H")):
        name, t = s(), s()
        s(), u("I")
        flags = u("B")
        out["props"].append((name, t, s() if flags & 4 else [function() for _ in range((flags & 1) + (flags >> 1 & 1))]))
    out["states"] = {}
    for _ in range(u("H")):
        state = s()
        out["states"][state] = {}
        for _ in range(u("H")):
            name = s()
            out["states"][state][name.lower()] = f = function()
            at["code"][state.lower(), name.lower()] = f.pop("at")
    if pos != len(data) or size not in (pos - start, pos - start + 4):
        raise PapyrusError("the file does not add up")
    return out


def append_edits(data: bytes, function: str, call: list) -> list[list]:
    """The edits [offset, old hex, new hex] that add one instruction to the end of a function (in the empty state).

    Only names already in the file's string table can be used, so nothing else moves: the instruction itself, the
    function's instruction count, its debug line (the last line's number again) and the script's size."""
    script = read_pex(data)
    names = {n.lower(): i for i, n in reversed(list(enumerate(script["strings"])))}
    op, *args = call
    if op not in CALLS:
        raise PapyrusError(f"can't append {op}")

    def value(v) -> bytes:
        if isinstance(v, bool):
            return struct.pack(">BB", 5, v)
        if isinstance(v, int):
            return struct.pack(">Bi", 3, v)
        if not isinstance(v, Id) or v.lower() not in names:
            raise PapyrusError(f"{v!r} is not a name in this script")
        return struct.pack(">BH", 1, names[v.lower()])

    new = struct.pack(">B", OPS.index(op)) + b"".join(value(a) for a in [*args[:3], len(args) - 3, *args[3:]])
    at, key = script["at"], ("", function.lower())
    if key not in at["code"]:
        raise PapyrusError(f"{script['name']} has no function {function}")
    start, end = at["code"][key]
    count = len(script["states"][""][key[1]]["code"])
    edits = [[at["size"], data[at["size"]:at["size"] + 4], None], [start, struct.pack(">H", count), struct.pack(">H", count + 1)],
             [end, b"", new]]
    lines = [pos for (_, state, name, kind), pos in at["debug"].items() if (state, name, kind) == (*key, 0)]
    if at["debug"]:
        if len(lines) != 1 or data[lines[0]:lines[0] + 2] != struct.pack(">H", count):
            raise PapyrusError(f"{function}: its debug lines don't match its instructions")
        last = lines[0] + 2 + 2 * count
        edits += [[lines[0], struct.pack(">H", count), struct.pack(">H", count + 1)], [last, b"", data[last - 2:last]]]
    edits[0][2] = struct.pack(">I", struct.unpack(">I", edits[0][1])[0] + len(new))
    return [[pos, old.hex(), fresh.hex()] for pos, old, fresh in sorted(edits)]
