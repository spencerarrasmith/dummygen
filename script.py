"""Decodes what a package says about its classes: constants, enums, structs, variables, function signatures, states.

The code of functions is skipped by its size and never decoded.
"""
import re
from dataclasses import dataclass, field

from .package import Object, PackageError

RETURN, PARAMETER = 0x400, 0x80         # property flags


@dataclass(eq=False)
class Field:
    object: Object = field(repr=False)
    next: Object = field(default=None, repr=False)

    @property
    def name(self): return self.object.name


@dataclass(eq=False)
class Const(Field):
    value: str = ""


@dataclass(eq=False)
class Enum(Field):
    values: list = field(default_factory=list)


@dataclass(eq=False)
class Property(Field):
    kind: str = ""                      # IntProperty, ArrayProperty, ...
    size: int = 1                       # of a static array
    flags: int = 0
    category: str = "None"
    size_enum: Object = None            # an enum that names the elements of a static array
    refers_to: Object = None            # the class, struct, enum or function it needs
    meta_class: Object = None           # of class<...>
    inner: "Property" = None            # of an array
    pair: tuple = ()                    # of a map


@dataclass(eq=False)
class Struct(Field):
    """Also the base of functions, states and classes."""
    super: Object = None
    line: int = 0
    children: list = field(default_factory=list, repr=False)      # in the order of the package
    flags: int = 0
    defaults: tuple = None              # where the default values start and end

    def all(self, kind): return [c for c in self.children if type(c) is kind]


@dataclass(eq=False)
class Function(Struct):
    native_index: int = 0
    precedence: int = 0
    friendly_name: str = ""


@dataclass(eq=False)
class State(Struct):
    pass


@dataclass(eq=False)
class Class(State):
    within: Object = None
    config: str = "None"
    components: dict = field(default_factory=dict)
    interfaces: list = field(default_factory=list)
    hide: list = field(default_factory=list)
    dont_sort: list = field(default_factory=list)
    expand: list = field(default_factory=list)
    collapse: list = field(default_factory=list)
    groups: list = field(default_factory=list)
    script_order: bool = False
    native_name: str = ""
    dll: str = "None"
    default: Object = None


PROPERTIES = {f"{k}Property" for k in ("Array", "Bool", "Byte", "Class", "Component", "Delegate", "Float", "Int", "Interface", "Map",
                                       "Name", "Object", "QWord", "Str", "Struct")}
TYPES = {"Const": Const, "Enum": Enum, "ScriptStruct": Struct, "Function": Function, "State": State, "Class": Class}


MADE = re.compile(r"__\w+(_0x[0-9A-Fa-f]+|__ChangeNotify(Func)?)$")


def compiler_made(name):
    """Rocket League's compiler adds classes, functions and variables of its own, such as __Car_TA__Init_0x1. UDK doesn't
    need them, and many of the names are longer than the 63 characters it allows."""
    return bool(MADE.match(name))


def is_field(o):
    """Rocket League's Core has an empty entry that calls itself a class. That isn't one."""
    return bool(o.body and o.body[1]) and (o.class_name in TYPES or o.class_name in PROPERTIES)


def decode(o):
    """A Field for one export."""
    r = o.reader(); licensee = o.package.licensee
    r.i32()                                                             # net index
    if o.class_name != "Class" and (name := r.name()) != "None": raise PackageError(f"unexpected property {name}")
    out = TYPES.get(o.class_name, Property)(o); out.next = r.obj()
    if isinstance(out, Struct): _struct(r, out, licensee)
    elif isinstance(out, Const): out.value = r.text()
    elif isinstance(out, Enum): out.values = r.names()
    else: _property(r, out, licensee)
    if r.pos != r.end: raise PackageError(f"{r.end - r.pos} bytes left over")
    return out


def _property(r, p, licensee):
    p.kind = p.object.class_name
    p.size = r.u16(); r.u16(); p.flags = r.u64(); p.category = r.name(); p.size_enum = r.obj()
    if p.flags & 0x20: r.u16()                                          # replicated: where its condition is
    if licensee >= 11: r.text()                                         # its name again
    match p.kind:
        case "ByteProperty" | "StructProperty": p.refers_to = r.obj()
        case "ObjectProperty" | "ComponentProperty" | "InterfaceProperty" | "ClassProperty":
            p.refers_to = r.obj()
            if licensee >= 32: r.name()
            if p.kind == "ClassProperty": p.meta_class = r.obj()
        case "BoolProperty":
            if licensee > 32: r.u32()                                   # 0 or 1. Seen in 34: probably where a new group of bits starts
        case "DelegateProperty": p.refers_to = r.obj(); r.obj()
        case "ArrayProperty": p.inner = decode(r.obj())
        case "MapProperty": p.pair = tuple(decode(o) if o else None for o in (r.obj(), r.obj()))


def _struct(r, s, licensee):
    s.super = r.obj(); r.i32(); first = r.obj(); r.i32()                # around the first child: the source text and C++ text
    s.line = r.i32(); r.i32(); r.i32(); r.skip(r.i32())                 # the last one is the size of the code
    if type(s) is Struct:
        s.flags = r.u32(); s.defaults = (r.pos, r.end); r.pos = r.end
    elif isinstance(s, Function):
        s.native_index, s.precedence, s.flags = r.unpack("HBI")
        if licensee >= 24: r.u32()
        if s.flags & 0x40: r.u16()                                      # replicated
        s.friendly_name = r.name()
    else:
        r.u32(); r.u16(); flags = r.u32()
        for _ in range(r.count(12)): r.name(), r.i32()                  # functions by name
        if isinstance(s, Class): _class(r, s, licensee)
        else: s.flags = flags
    while first:
        s.children.append(decode(first)); first = s.children[-1].next


def _class(r, c, licensee):
    c.flags = r.u32()
    if licensee >= 1: r.u32()
    c.within = r.obj(); c.config = r.name()
    for _ in range(r.count(12)): name = r.name(); c.components[name] = r.obj()
    for _ in range(r.count(8)): c.interfaces.append(r.obj()); r.i32()
    c.dont_sort, c.hide, c.expand, c.collapse = r.names(), r.names(), r.names(), r.names()
    c.script_order = bool(r.i32()); c.groups = r.names(); c.native_name = r.text()
    if licensee >= 21: r.text(); r.i32(); r.names()
    c.dll = r.name(); c.default = r.obj()
    if licensee:                                                        # all states by name
        for _ in range(r.count(12)): r.name(), r.i32()
