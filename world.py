"""Several packages together: finds what they refer to in each other, and reads default values.

Default values are plain Python: bool, int, float, Text, Name, EnumValue, Object or None, a list for a dynamic array, and
for structs and objects a dict with (name, index in a static array) as keys.
"""
from . import script
from .package import CLASS_DEFAULT, COOKED, HAS_STACK, Package, PackageError, Reader


class Text(str): pass
class Name(str): pass
class EnumValue(str): pass


class Unknown:
    """An array of a type that's declared in a package that isn't loaded."""
    def __init__(self, reason): self.reason = reason


IMMUTABLE, IMMUTABLE_COOKED = 0x20, 0x80                # struct flags
OBJECTS = ("ObjectProperty", "ComponentProperty", "ClassProperty", "InterfaceProperty")


class World:
    def __init__(self, packages):
        self.packages = {p.title.lower(): p for p in packages}
        self.paths = {}; self._fields = {}; self._members = {}; self._defaults = {}; self._inner = {}; self.errors = {}; self.fallback = None
        for p in packages:
            for o in p.exports: self.paths.setdefault(o.path.lower(), o)

    @classmethod
    def load(cls, paths): return cls([Package.load(p) for p in paths])

    def resolve(self, o):
        """The export that an import stands for, or None if its package isn't loaded. `fallback` can be a World to look in then."""
        if not o or not o.is_import: return o
        return self.paths.get(o.path.lower()) or (self.fallback.paths.get(o.path.lower()) if self.fallback else None)

    def field(self, o):
        """The decoded class, struct, enum, ... of an import or export, or None."""
        o = self.resolve(o)
        if not o or not script.is_field(o): return None
        if o not in self._fields:
            try: self._remember(script.decode(o))
            except (PackageError, UnicodeDecodeError) as e: self._fields[o] = None; self.errors[o.path] = str(e)
        return self._fields[o]

    def _remember(self, f):
        self._fields[f.object] = f
        for c in getattr(f, "children", ()): self._remember(c)

    def classes(self, package): return [c for o in package.exports if o.class_name == "Class" and (c := self.field(o))]

    def chain(self, struct):
        """The struct or class and what it's based on, itself first."""
        out = []
        while struct and struct not in out: out.append(struct); struct = self.field(struct.super)
        return out

    def is_a(self, cls, name): return any(c.name == name for c in self.chain(cls))

    def member(self, struct, name):
        """The variable of a struct or class by its name, inherited ones included."""
        for s in self.chain(struct):
            if s not in self._members: self._members[s] = {p.name.lower(): p for p in s.all(script.Property)}
            if p := self._members[s].get(name.lower()): return p
        return None

    def comments(self):
        """{path in lower case: {tag: value}}. Only packages that weren't cooked have these. ToolTip is the comment."""
        out = {}
        for p in self.packages.values():
            for o in p.exports:
                if o.class_name != "MetaData": continue
                r = o.reader(); r.i32(); r.name()
                for _ in range(r.count(8)):
                    of = r.obj(); tags = {r.name(): r.text() for _ in range(r.count(12))}; tags.pop("OrderIndex", None)
                    if of and tags: out[of.path.lower()] = tags
        return out

    def inside(self, o):
        """The exports whose outer object is this one."""
        if o.package not in self._inner:
            table = self._inner[o.package] = {}
            for e in o.package.exports: table.setdefault(e.outer_index, []).append(e)
        return self._inner[o.package].get(o.index, [])

    # ------------------------------------------------------------------ default values

    def defaults(self, o):
        """Like read_defaults, but whatever can't be read is empty and noted in `errors`."""
        return self._attempt(o, lambda: self.read_defaults(o))

    def _attempt(self, o, read):
        try: return read()
        except (PackageError, UnicodeDecodeError) as e: self.errors[o.path] = f"default values: {e}"; return {}

    def read_defaults(self, o):
        """The values that an object stores: those that differ from its archetype."""
        r = o.reader(); cls = self.field(o.cls)
        if o.class_name in ("DominantDirectionalLightComponent", "DominantSpotLightComponent") and not o.flags & CLASS_DEFAULT:
            r.skip(2 * r.count(2))                      # their shadow map
        if o.flags & HAS_STACK:
            node = r.i32(); r.i32(); r.u32(); r.u16()
            if r.count(): raise PackageError(f"{o.path} has a saved state stack")
            if node: r.i32()
        chain = self.chain(cls); top = chain[-1].super if chain else o.cls                      # `top` is only set if its package is missing
        component = any(c.name == "Component" for c in chain) or bool(top) and top.name.endswith("Component")
        if component and not o.flags & CLASS_DEFAULT:
            r.i32()                                     # the class that owns the template
            if self.in_default(o): r.name()
        r.i32()                                         # net index
        return self._tagged(r, cls)

    def class_defaults(self, cls):
        """Everything that a class's default object has, with what it inherits."""
        if cls not in self._defaults:
            parent = self.field(cls.super); default = self.resolve(cls.default)
            self._defaults[cls] = {**(self.class_defaults(parent) if parent else {}), **(self.defaults(default) if default else {})}
        return self._defaults[cls]

    def struct_defaults(self, s):
        """What a struct's variables start with, for those that aren't zero or empty."""
        if s not in self._defaults:
            base = self.field(s.super); self._defaults[s] = {**(self.struct_defaults(base) if base else {}), **self._attempt(s.object, lambda: self._tagged(Reader(s.object.package, *s.defaults), s))}
        return self._defaults[s]

    @staticmethod
    def in_default(o):
        while o:
            if o.flags & CLASS_DEFAULT: return True
            o = o.outer
        return False

    def _tagged(self, r, struct):
        out = {}
        while (name := r.name()) != "None":
            kind = r.name(); size, index = r.unpack("ii")
            enum = r.name() if kind in ("StructProperty", "ByteProperty") else None         # or the struct's name
            if kind == "BoolProperty": out[name, index] = bool(r.u8()); continue
            inner = Reader(r.package, r.pos, r.pos + size); r.skip(size)
            out[name, index] = self._value(inner, self.member(struct, name), kind, size, enum)
            if inner.pos != inner.end and not isinstance(out[name, index], Unknown):
                raise PackageError(f"{name}: {inner.end - inner.pos} bytes left over")
        return out

    def _value(self, r, p, kind, size=None, tag=None):
        """One value. `size` is only known for tagged ones, the others are packed."""
        if p and p.kind != kind: p = None               # it had another type when it was saved
        match kind:
            case "BoolProperty": return bool(r.u8())
            case "IntProperty": return r.i32()
            case "QWordProperty": return r.u64()
            case "FloatProperty": return r.unpack("f")
            case "StrProperty": return Text(r.text())
            case "NameProperty": return Name(r.name())
            case "ByteProperty": return EnumValue(r.name()) if size == 8 or size is None and p and p.refers_to else r.u8()
            case "DelegateProperty": owner = r.obj(); return {("Object", 0): owner, ("Function", 0): Name(r.name())}
            case "StructProperty": return self._struct(r, p, tag)
            case "ArrayProperty": return self._array(r, p)
            case _ if kind in OBJECTS: return r.obj()
        raise PackageError(f"no reader for {kind}")

    def _struct(self, r, p, tag):
        s = self.field(p.refers_to) if p else self._struct_named(tag)
        if not s: return Unknown(f"struct {tag or p.refers_to.name} isn't in the packages") if tag is None else self._tagged(r, None)
        packed = IMMUTABLE | (IMMUTABLE_COOKED if r.package.flags & COOKED else 0)
        if not any(c.flags & packed for c in self.chain(s)): return self._tagged(r, s)
        # The struct's own variables come before those of what it's based on: a Plane starts with W
        return {(m.name, i): self._value(r, m, m.kind) for c in self.chain(s) for m in c.all(script.Property) for i in range(m.size)}

    def _struct_named(self, name):
        return next((self.field(o) for p in self.packages.values() for o in p.exports if o.class_name == "ScriptStruct" and o.name == name), None)

    def _array(self, r, p):
        n = r.count()
        if not n: return []
        if not p: return Unknown("the array's declaration isn't in the packages")
        start = r.pos
        # Bytes with an enum are stored as names or as numbers. The size tells which
        if p.inner.kind == "ByteProperty": return [EnumValue(r.name()) if r.end - start == 8 * n else r.u8() for _ in range(n)]
        return [self._value(r, p.inner, p.inner.kind) for _ in range(n)]
