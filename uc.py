"""Writes classes as UnrealScript: declarations and default values, never code.

Without a Target, everything is written as it was declared. With one, whatever UDK couldn't compile becomes a comment.
"""
import re
import struct
from collections import Counter
from decimal import Decimal

from .package import NATIVE, Object
from .script import PARAMETER, RETURN, Const, Enum, Function, Property, State, Struct, compiler_made
from .world import OBJECTS, EnumValue, Name, Text, Unknown

PUBLIC = 0x4 << 32                      # object flag

# flag, modifier. In the order they're written
VARIABLE = [(0x40 << 32, "privatewrite"), (0x80 << 32, "protectedwrite"), (0x1 << 32, "repnotify"), (0x2 << 32, "interp"),
            (0x4 << 32, "nontransactional"), (0x8 << 32, "editoronly"), (0x10 << 32, "notforconsole"), (0x20 << 32, "repretry"),
            (0x100 << 32, "archetype"), (0x200 << 32, "edithide"), (0x400 << 32, "edittextbox"), (0x1000 << 32, "crosslevelpassive"),
            (0x2000 << 32, "crosslevelactive"), (0x100000, "init"), (0x1000, "native"), (0x2, "const"), (0x40, "editfixedsize"),
            (0x20000, "editconst"), (0x800000, "noexport"), (0x8, "export"), (0x1000000, "noimport"), (0x2000000, "noclear"),
            (0x4000000, "editinline"), (0x10000000, "editinlineuse"), (0x200000, "duplicatetransient"), (0x40000000, "databinding"),
            (0x80000000, "serializetext"), (0x20000000, "deprecated"), (0x40000, "globalconfig"), (0x4000, "config"),
            (0x8000, "localized"), (0x2000, "transient"), (0x4, "input")]
ARGUMENT = [(0x2, "const"), (0x10, "optional"), (0x100, "out"), (0x800, "coerce"), (0x200, "skip"), (0x100000, "init")]
FUNCTION = [(0x20000, "public"), (0x40000, "private"), (0x80000, "protected"), (0x1, "final"), (0x2000, "static"), (0x100, "simulated"),
            (0x20, "singular"), (0x4, "iterator"), (0x8, "latent"), (0x200, "exec")]
STRUCT = [(0x1, "native"), (0x2, "export"), (0x8, "transient"), (0x10, "atomic"), (0x20, "immutable"), (0x40, "strictconfig"),
          (0x80, "immutablewhencooked"), (0x100, "atomicwhencooked")]
CLASS = [(0x1, "abstract"), (0x8, "transient"), (0x100, "noexport"), (0x400, "perobjectconfig"), (0x800, "nativereplication"),
         (0x1000, "editinlinenew"), (0x2000, "collapsecategories"), (0x2000000, "deprecated"), (0x4000000, "hidedropdown")]
INHERITED = {"transient": "notransient", "editinlinenew": "noteditinlinenew", "perobjectconfig": "noperobjectconfig",
             "collapsecategories": "dontcollapsecategories"}
SIMPLE = {"BoolProperty": "bool", "IntProperty": "int", "FloatProperty": "float", "StrProperty": "string", "NameProperty": "name",
          "QWordProperty": "qword", "ByteProperty": "byte", "StructProperty": "?", "MapProperty": "map{}"}

# These only get in the way: UDK shouldn't stop anyone from reading or editing a dummy
DUMMY_DROPS = {"private", "protected", "privatewrite", "protectedwrite", "editconst", "init", "repretry"}


def words(flags, table): return [w for f, w in table if flags & f]


def number(value):
    """The shortest decimal that gives the same 32-bit float, never with an exponent."""
    if value != value or value in (float("inf"), float("-inf")): return "0.0"
    for digits in range(6, 10):
        text = f"{value:.{digits}g}"
        if struct.pack("<f", float(text)) == struct.pack("<f", value): break
    text = format(Decimal(text), "f")
    if "." not in text: text += ".0"
    return text + "0" if text.endswith(".") else text


class Writer:
    def __init__(self, world, target=None, comments=None, older=()):
        """`older`: Worlds of uncooked packages, to take icons for the editor from. The game's own packages have none."""
        self.older = older
        self.world, self.target, self.notes = world, target, comments if comments is not None else world.comments()
        self.left_out = Counter()
        self.lost = {}                                  # class: [(setting, its type)] that a filter has removed

    # ------------------------------------------------------------------ what UDK knows

    def missing(self, o): return bool(self.target and o and not self.target.has(o))

    def lacks(self, p):
        """The first type that a variable or parameter needs and UDK doesn't have, or None."""
        if p.kind == "MapProperty" and self.target: return "map"
        if p.inner: return self.lacks(p.inner)
        if self.target and self.type(p, "") == "?": return p.kind           # a type that only the game has
        o = p.refers_to
        if p.kind == "DelegateProperty" and o:
            if self.target and not self.target.has_delegate(o): return o.name
            o = o.outer
        if p.kind == "ClassProperty": o = p.meta_class
        return next((x.name for x in (o, p.size_enum) if self.missing(x)), None)

    def out(self, reason):
        name = reason.removesuffix(" is missing")
        if self.target and name != reason and name.lower() in self.target.filtered_names: reason = f"{name} is filtered out"
        self.left_out[reason] += 1; return f"  // {reason}"

    # ------------------------------------------------------------------ types and variables

    def type(self, p, owner):
        o = p.refers_to
        match p.kind:
            case "ArrayProperty":
                inner = self.type(p.inner, owner); return f"array<{inner}{' ' if inner.endswith('>') else ''}>"
            case "ClassProperty": return f"class<{p.meta_class.name}>" if p.meta_class and p.meta_class.name != "Object" else "class"
            case "DelegateProperty":
                return f"delegate<{o.outer.name + '.' if o.outer.name.lower() != owner.lower() else ''}{o.name}>" if o else "delegate"
        return o.name if o else SIMPLE.get(p.kind, "?")

    def modifiers(self, p):
        """What was written in front of the type, except for what the compiler adds by itself. `protected` isn't stored."""
        found = words(p.flags, VARIABLE)
        if not p.object.flags & PUBLIC: found.insert(0, "private")
        component = p.kind == "ComponentProperty" or p.inner and p.inner.kind == "ComponentProperty"
        implied = {"export", "editinline"} if component or p.flags & 0x200000 and not p.flags & 0x800000 else set()
        if p.flags & 0x40000: implied.add("config")
        if p.flags & 0x8000: implied.add("const")
        if (p.inner or p).kind not in (*OBJECTS, "MapProperty"): implied.add("export")
        if p.kind not in ("ArrayProperty", "StrProperty"): implied.add("init")
        found = [w for w in found if w not in implied]
        if not self.target: return found
        # UDK only takes `native` variables in native classes, which dummies can't be. Neither they nor `transient` ones are saved in maps
        if "native" in found: found = [w for w in found if w not in ("native", "transient")] + ["transient"]
        return [w for w in found if w not in DUMMY_DROPS]

    def variable(self, p, owner, tab=""):
        """`owner` is the name of the class or struct, which is the default category."""
        group = "" if not p.flags & 0x1 else "()" if p.category in (owner, "None") else f"({p.category})"
        size = f"[{p.size_enum.name if p.size_enum else p.size}]" if p.size > 1 else ""
        tags = self.notes.get(p.object.path.lower(), {}); extra = "|".join(f"{k}={v}" for k, v in tags.items() if k != "ToolTip")
        line = " ".join([f"var{group}", *(w for w in self.modifiers(p) if not (self.target and tab and w == "config")), self.type(p, owner), p.name + size + (f"<{extra}>" if extra else "")]) + ";"
        if lacks := self.lacks(p):
            if p.flags & 0x1 and lacks.lower() in self.target.filtered_names: self.lost.setdefault(owner, []).append((p.name, lacks))
            return f"{tab}//{line}{self.out(f'{lacks} is missing')}"
        if self.target and not tab and self.cpp(p): return f"{tab}//{line}{self.out('only for C++')}"
        return self.comment(p, tab) + tab + line

    @staticmethod
    def cpp(p):
        """Native pointers and containers, which scripts can't use. Those in structs stay, because a struct could end up empty."""
        o = (p.inner or p).refers_to
        return bool(p.flags & 0x1000 and o and (o.name == "Pointer" or o.name.endswith("_Mirror")))

    def comment(self, f, tab=""):
        text = self.notes.get(f.object.path.lower(), {}).get("ToolTip", "").strip().replace("*/", "* /")
        if not text: return ""
        if self.target: text = re.sub(r"(?<!:)//+", " ", text)
        # UDK overlooks the end of a comment behind // in the same line
        if "\n" not in text and "//" not in text: return f"{tab}/** {text} */\n"
        return f"{tab}/**\n" + "".join(f"{tab} * {l.strip()}".rstrip() + "\n" for l in text.splitlines()) + f"{tab} */\n"

    # ------------------------------------------------------------------ constants, enums, structs

    def const(self, c):
        value = re.sub(r"^(-?\d+)[qiul]+$", r"\1", c.value, flags=re.I) if self.target else c.value           # 10800q is a 64-bit number in the game
        return f"const {c.name} = {value};"

    def enum(self, e, tab=""):
        values = e.values[:-1] if e.values and e.values[-1].upper().endswith("_MAX") else e.values       # UDK adds it again
        return self.comment(e, tab) + f"{tab}enum {e.name}\n{tab}{{\n" + ",\n".join(f"{tab}\t{v}" for v in values) + f"\n{tab}}};"

    def struct(self, s, cls=None):
        """`cls` is the class it's written in. Without one, that's a _Types_ class."""
        flags = s.flags & ~(0x10 if s.flags & 0x20 else 0) & ~(0x100 if s.flags & 0x80 else 0)      # immutable means atomic
        head = " ".join(["struct", *(w for w in words(flags, STRUCT) if not (self.target and w == "export")), s.name])
        if s.super: head += f" extends {self.target.scope(s, cls) if self.target else ''}{s.super.name}"
        lines = [self.enum(e, "\t") for e in reversed(s.all(Enum))] + [self.variable(p, s.name, "\t") for p in s.all(Property)]
        values = self.values(self.world.struct_defaults(s), s, None, {}, "\t\t", plain=not s.super)
        if values: lines += ["", "\tstructdefaultproperties", "\t{", *values, "\t}"]
        return self.comment(s) + head + "\n{\n" + "\n".join(lines) + "\n};"

    # ------------------------------------------------------------------ functions

    def function(self, f, owner, tab=""):
        """Its signature with an empty body. None for what the compiler adds by itself."""
        flags = f.flags; words_ = words(flags, FUNCTION); dummy = self.target is not None
        if "public" in words_: words_.remove("public")
        if "private" in words_ and "final" in words_: words_.remove("final")
        if flags & 0x1000000 and "simulated" in words_: words_.remove("simulated")
        if flags & 0x40: words_.insert(0, ("reliable " if flags & 0x80 else "unreliable ") + ("server" if flags & 0x200000 else "client"))
        if flags & 0x400: words_.insert(0, f"native({f.native_index})" if f.native_index else "native")
        if flags & 0x100000: kind = "delegate"
        elif flags & 0x1000: kind = "preoperator" if flags & 0x10 else f"operator({f.precedence})" if f.precedence else "postoperator"
        else: kind = "event" if flags & 0x800 else "function"
        if dummy: words_ = [w for w in words_ if not w.startswith("native") and w not in DUMMY_DROPS and not (w == "final" and kind == "delegate")]
        parameters = [p for p in f.all(Property) if p.flags & PARAMETER]
        result = next((p for p in parameters if p.flags & RETURN), None)
        shown = ", ".join(" ".join([*words(p.flags, ARGUMENT), self.type(p, owner), p.name + (f"[{p.size}]" if p.size > 1 else "")])
                          for p in parameters if p is not result)
        name = f.friendly_name if flags & 0x1000 else f.name
        line = " ".join([*words_, kind, *(["coerce"] if result and result.flags & 0x800 and not dummy else []), *([self.type(result, owner)] if result else []), name]) + f"({shown})"
        if not dummy: return self.comment(f, tab) + tab + line + (";" if flags & 0x400 else " {}")
        why = next((f"{x} is missing" for p in parameters if (x := self.lacks(p))), None)
        if flags & (0x1000 | 0x4 | 0x8): why = "needs native code"
        elif base := self.overrides(f): why = f"overrides {base}"
        interface = f.object.outer.class_name == "Class" and self.interface(self.world.field(f.object.outer))
        if interface and flags & 0x2000: why = "static, in an interface"
        return f"{tab}//{line};{self.out(why)}" if why else self.comment(f, tab) + tab + line + (";" if interface else " {}")

    def overrides(self, f):
        """The class that already has this function. An empty one would switch the original off."""
        outer = self.world.field(f.object.outer); state = type(outer) is State
        cls = self.world.field(outer.object.outer) if state else outer
        for c in self.target.chain(cls)[0 if state else 1:]:
            if any(g.name.lower() == f.name.lower() for g in c.all(Function)): return c.name

    def state(self, s, owner):
        head = " ".join(["auto"] * bool(s.flags & 0x2) + ["simulated"] * bool(s.flags & 0x4) + [f"state{'()' if s.flags & 0x1 else ''}", s.name])
        if s.super and s.super.name != s.name: head += f" extends {s.super.name}"
        return self.comment(s) + head + "\n{\n" + "".join(self.function(f, owner, "\t") + "\n" for f in reversed(s.all(Function)) if not (self.target and compiler_made(f.name))) + "}"

    # ------------------------------------------------------------------ default values

    def values(self, values, cls, of, inherited, tab, plain=False):
        """Lines for the values of an object or struct. `of` is the object, and `inherited` what it's based on.
        `plain`: nothing is inherited, so zeros can be left out."""
        lines = []
        for (name, index), value in values.items():
            p = self.world.member(cls, name) if cls else None
            if name == "ReplacementPrimitive" and value is None or p and p.flags & 0x2000 and not value: continue
            if plain and self.same(value, self.zero(value)): continue
            before = inherited.get((name, index))
            if self.same(value, before): continue
            if name.startswith("__") and name.endswith("__Delegate"): name = name[2:-10]; value = value["Function", 0]
            key = f"{name}({index})" if index or p and p.size > 1 else name
            if p and p.kind == "DelegateProperty" and isinstance(value, dict):
                if value["Function", 0] != "None": lines.append(f"{tab}//{name}{self.out('a callback')}")
                continue
            why = self.refuses(p, cls, p.name if p else name) or self.beyond(p, index)
            if isinstance(value, Unknown): lines.append(f"{tab}//{key}{self.out(value.reason)}"); continue
            if isinstance(value, list):
                before = before if isinstance(before, list) else []
                if len(before) <= len(value) and all(self.same(a, b) for a, b in zip(value, before)): start = len(before)
                else: start = 0; lines.append(f"{tab}{'//' if why else ''}{name}.Empty")
                entries = [(f"{name}({i})", value[i]) for i in range(start, len(value))]
                if p and p.inner.kind == "ComponentProperty": entries = [(None, v) for _, v in entries if v]
            else: entries = [(key, value)]
            for k, v in entries:
                text, problem = self.value(v, p.inner if p and p.inner else p, of, isinstance(value, list)); problem = why or problem
                if self.target and text == "()" and not isinstance(value, list): continue
                line = f"{name}.Add({text})" if k is None else f"{k}={text}"
                lines.append(f"{tab}//{line}{self.out(problem)}" if problem else tab + line)
        return lines

    def refuses(self, p, cls, name):
        """Why UDK wouldn't take a value for this variable, or None."""
        if not self.target: return None
        if not (q := self.target.member(cls, name)): return f"{name} is missing"
        if q.flags & 0x4000: return "set in an .ini file"
        if q.flags & 0x8000: return "set in a localization file"
        if lacks := self.lacks(q): return f"{lacks} is missing"
        if p and q.kind != p.kind: return "another type in UDK"

    def beyond(self, p, index):
        """An array with the size of an enum is shorter if UDK's version of that enum has fewer values."""
        e = self.target.field(p.size_enum) if self.target and p and p.size_enum else None
        if e and index >= len([v for v in e.values if not v.upper().endswith("_MAX")]): return f"{e.name} is shorter in UDK"

    @staticmethod
    def same(value, before):
        """Whether a value is the inherited one. Subobjects are copied for each class, so those count as the same."""
        if isinstance(value, Object) and isinstance(before, Object):
            while value:
                if value.path.lower() == before.path.lower(): return True
                value = value.archetype if value.archetype and value.archetype.name == value.name else None
            return False
        if isinstance(value, list) and isinstance(before, list): return len(value) == len(before) and all(map(Writer.same, value, before))
        return value == before and type(value) is type(before)

    def value(self, v, p, of, new=False):
        """(text, what's wrong with it or None). `new`: an array element, so a struct starts with its own defaults."""
        if isinstance(v, bool): return str(v).lower(), None
        if isinstance(v, EnumValue):
            bad = p and p.refers_to and self.target and not self.target.has_value(p.refers_to, v)
            return v, f"{v} is missing" if bad else None
        if isinstance(v, Name): return (v if re.fullmatch(r"\w+", v) else f'"{v}"'), None
        if isinstance(v, Text): return '"' + v.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "") + '"', None
        if isinstance(v, float): return number(v), None
        if isinstance(v, int):
            if self.target and p and p.kind == "QWordProperty": return "(A=%d,B=%d)" % struct.unpack("<ii", struct.pack("<Q", v)), None        # a struct in UDK
            return str(v), None
        if v is None: return "None", None
        if isinstance(v, Object): return self.reference(v, of)
        if isinstance(v, Unknown): return "()", v.reason
        if isinstance(v, list):
            parts = [self.value(x, p.inner if p and p.inner else p, of, True) for x in v]
            return f"({','.join(t for t, _ in parts)})", next((w for _, w in parts if w), None)
        s = self.world.field(p.refers_to) if p and p.kind == "StructProperty" else None; parts, bad = [], None
        start = self.world.struct_defaults(s) if s and new else {}
        for (name, index), x in v.items():
            q = self.world.member(s, name) if s else None
            if s and new and self.same(x, start.get((name, index), self.zero(x))): continue
            if isinstance(x, Unknown) or x is None and name == "ReplacementPrimitive" or isinstance(x, list) and not x: continue
            if s and self.target and (not (known := self.target.member(s, name)) or self.lacks(known)): continue          # the other fields still count
            if self.target and q and (q.kind == "QWordProperty" and not x or q.flags & 0x8000): continue        # UDK takes localized ones only from .int files
            text, problem = self.value(x, q, of, new); bad = bad or problem
            if self.target and text == "()": continue
            parts.append(f"{name}{f'[{index}]' if index or q and q.size > 1 else ''}={text}")
        return f"({','.join(parts)})", bad

    @staticmethod
    def zero(v):
        """What a value of this type is when nothing sets it."""
        if isinstance(v, dict): return {k: Writer.zero(x) for k, x in v.items()}
        if v is None or isinstance(v, (Object, Unknown)): return None
        return Name("None") if isinstance(v, Name) else v if isinstance(v, EnumValue) and v.endswith("_None") else type(v)()

    def reference(self, o, of):
        if o.class_name == "Class": return f"class'{o.name}'", f"{o.name} is missing" if self.missing(o) else None
        root = of
        while root and root.outer and self.world.in_default(root.outer): root = root.outer
        x, gone = o, None
        while x and x.outer:
            if self.missing(x.cls): gone = x.class_name          # then the whole block is a comment
            if x.outer is root: return o.name, f"{gone or o.name} is missing" if self.target and (gone or self.absent(o)) else None           # a subobject
            x = x.outer
        path = o.path if o.is_import else o.path.split(".", 1)[1] if self.world.in_default(o) else o.path
        text = f"{o.class_name}'{path}'"
        if self.target and "Default__" in path: return text, "a part of another class"
        if self.target and not self.target.has_asset(o): return text, "not a package of UDK"
        return text, None

    def absent(self, o):
        """Whether a subobject comes from a class of UDK that doesn't have it there. The game has added some."""
        while o:                                        # up to where it was added, across packages
            if o.path.lower() in self.target.udk.paths: return False
            first = o; o = self.world.resolve(o.archetype) or o.archetype if o.archetype and o.archetype.name == o.name else None
        o = first; package = o.path.split(".")[0].lower()
        return package in self.target.udk.packages and not (
            o.outer and any(f"{package}.default__{c.name.lower()}" == o.outer.path.lower() for c in self.target.written.values()))

    def icons(self, c):
        """What older dummies show in the editor for an actor: blocks for the sprites and arrows that they added."""
        have = {o.name.lower() for x in self.target.chain(c) for w in (self.world, self.target.udk) if (d := w.resolve(x.default)) for o in w.inside(d)}
        blocks = []
        for world in self.older:
            old = next((x for p in world.packages.values() for x in world.classes(p) if x.name.lower() == c.name.lower()), None)
            default = old and world.resolve(old.default)
            for o in world.inside(default) if default else ():
                if o.class_name not in ("SpriteComponent", "ArrowComponent") or o.name.lower() in have or o.archetype and o.archetype.name == o.name: continue
                have.add(o.name.lower()); blocks.append((Writer(world, comments={}).subobject(o, "\t"), o.name))
        return blocks

    def subobject(self, o, tab):
        """A Begin Object block, or nothing if it doesn't add anything."""
        cls = self.world.field(o.cls); base = o.archetype if o.archetype and o.archetype.name == o.name else None
        inner = [l for x in self.world.inside(o) for l in self.subobject(x, tab + "\t")]
        source = self.world.resolve(base)
        inherited = self.world.defaults(source) if source else self.world.class_defaults(cls) if cls and not base else {}
        values = self.values(self.world.defaults(o), cls, o, inherited, tab + "\t")
        if base and not values and not inner: return []
        if base and self.missing(o.cls): return [f"{tab}//Begin Object Name={o.name}{self.out(f'{o.class_name} is missing')}"]
        if base and self.target and self.absent(o): return [f"{tab}//Begin Object Name={o.name}{self.out(f'{o.name} is missing')}"]
        head = f"{tab}Begin Object Name={o.name}" if base else f"{tab}Begin Object Class={o.class_name} Name={o.name}"
        if not base and self.missing(o.cls): return [f"{tab}//{head.strip()}{self.out(f'{o.class_name} is missing')}"]
        return [head, *inner, *values, f"{tab}End Object"]

    # ------------------------------------------------------------------ classes

    def cls(self, c):
        """The whole file of a class."""
        kinds = [(Const, self.const), (Enum, self.enum)]
        blocks = [f"// {c.name} of {c.object.package.title}, generated by dummygen. Declarations only.\n{self.comment(c)}{self.head(c)}"]
        for kind, write in kinds:
            if found := [write(x) for x in reversed(c.all(kind)) if not self.moved(x)]: blocks.append(("\n" if kind is Const else "\n\n").join(found))
        blocks += [self.struct(s, c) for s in reversed(c.all(Struct)) if not self.moved(s)]
        shown = [p for p in c.all(Property) if not re.fullmatch(r"__\w+__Delegate|VfTable_\w+", p.name) and not (self.target and compiler_made(p.name))]
        functions = [f for f in reversed(c.all(Function)) if not (self.target and compiler_made(f.name))]
        if shown: blocks.append("\n".join(self.variable(p, c.name) if not (why := self.hidden(c, p)) else f"//var {p.name};{self.out(why)}" for p in shown))
        if found := [self.function(f, c.name) for f in functions]: blocks.append("\n".join(found))
        blocks += [self.state(s, c.name) for s in reversed(c.all(State))]
        if (default := self.world.resolve(c.default)) and not self.interface(c):
            parent = self.world.field(c.super)
            lines = [l for o in self.world.inside(default) for l in self.subobject(o, "\t")]
            lines += self.values(self.world.defaults(default), c, default, self.world.class_defaults(parent) if parent else {}, "\t")
            if self.older and self.world.is_a(c, "Actor"):
                for block, name in self.icons(c): lines = [*block, *lines, f"\tComponents.Add({name})"]
            blocks.append("\n".join(["defaultproperties", "{", *lines, "}"]))
        return "\n\n".join(blocks) + "\n"

    def types(self, package, found):
        """The class for enums and structs that the game has added to a class of UDK."""
        needs = "".join(f"\n\tdependson({n})" for n in self.target.types_depend_on(package, found))
        blocks = [f"// Generated by dummygen: what the game adds to classes that UDK has.\nclass {self.target.types_name(package)} extends Object\n\tabstract{needs};"]
        blocks += [self.enum(e) for e in found if isinstance(e, Enum)] + [self.struct(s) for s in self.target.ordered([s for s in found if isinstance(s, Struct)])]
        return "\n\n".join(blocks) + "\n"

    def moved(self, x): return bool(self.target) and x.object.path.lower() in self.target.moved

    def hidden(self, c, p):
        """A variable that UDK's version of a parent class already has can't be declared again."""
        if not self.target: return None
        base = next((b for b in self.target.chain(c)[1:] if any(q.name.lower() == p.name.lower() for q in b.all(Property))), None)
        return f"{base.name} has it" if base else None

    def interface(self, c): return c.flags & 0x4000 and self.world.is_a(c, "Interface")

    def head(self, c):
        parent = self.world.field(c.super); found = []
        if self.interface(c):
            return f"interface {c.name}{f' extends {c.super.name}' if c.super and c.super.name != 'Interface' else ''}" + ("\n\tnative" if c.object.flags & NATIVE and not self.target else "") \
                + "".join(f"\n\tdependson({n})" for n in (self.target.depends_on(c) if self.target else [])) + ";"
        if c.object.flags & NATIVE and not self.target: found.append(f"native({c.native_name})" if c.native_name else "native")
        for flag, word in CLASS:
            if self.target and word in ("noexport", "nativereplication", "hidedropdown"): continue      # only for C++ and the editor's lists
            had = word in INHERITED and parent and parent.flags & flag
            if c.flags & flag and not had: found.append(word)
            elif had and not c.flags & flag: found.append(INHERITED[word])
        if c.flags & 0x4 and not (parent and parent.flags & 0x4 and parent.config == c.config): found.append(f"config({c.config})" if c.config != "None" else "config")
        if self.world.is_a(c, "Actor") and bool(c.flags & 0x200) != bool(parent.flags & 0x200):
            found.append("placeable" if c.flags & 0x200 else "notplaceable")
        interfaces = [i.name for i in c.interfaces if not self.target or self.target.can_implement(c, i)]
        if interfaces: found.append(f"implements({', '.join(interfaces)})")
        if self.target and (needs := self.target.depends_on(c)): found += [f"dependson({n})" for n in needs]
        for word, own, theirs in (("hidecategories", c.hide, parent and parent.hide), ("dontsortcategories", c.dont_sort, parent and parent.dont_sort),
                                  ("autoexpandcategories", c.expand, parent and parent.expand), ("autocollapsecategories", c.collapse, parent and parent.collapse),
                                  ("classgroup", c.groups, None)):
            if new := [n for n in own if n not in (theirs or [])]: found.append(f"{word}({', '.join(new)})")
        if gone := [n for n in (parent.hide if parent else []) if n not in c.hide]: found.append(f"showcategories({', '.join(gone)})")
        if c.script_order and not (parent and parent.script_order): found.append("forcescriptorder(true)")
        inherited = parent and parent.within and c.within and parent.within.name == c.within.name
        within = f" within {c.within.name}" if c.within and not self.missing(c.within) and c.within.name != "Object" and not inherited else ""
        return f"class {c.name}{f' extends {c.super.name}' if c.super else ''}{within}" + "".join(f"\n\t{w}" for w in found) + ";"
