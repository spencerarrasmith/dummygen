"""What UDK's own packages have, and which of the game's classes have to be written for the rest to compile."""
from .package import NATIVE
from .script import PARAMETER, Class, Function, Property, State, Struct, compiler_made


class Target:
    """`game` is the World to write dummies of, `udk` the World of the compiled packages they'll be used with.

    Packages that UDK doesn't have are written completely. Of the ones it does have (Core, Engine, GFxUI), only what the
    others need and UDK lacks: new classes, and new enums and structs in a class called _Types_<Package>.

    `drop` has names of classes in lower case that aren't wanted. They count as missing, so what refers to them becomes a
    comment. Two things survive: classes that others are based on, and the enums and structs that others need, which move
    to _Types_<Package> as well.
    """
    def __init__(self, game, udk, drop=()):
        self.game, self.udk = game, udk
        self.own = [p for n, p in game.packages.items() if n not in udk.packages]
        self.written = {}                               # path in lower case: class
        self.moved = {}                                 # path in lower case: enum or struct
        self.loose = set()                              # (class, other class): only for a delegate, so the order isn't declared
        self.titles = {}
        self.unreadable = {}                            # path: why something that's needed can't be written
        self.assets = {o.path.lower().split(".")[0] for p in udk.packages.values() for o in p.imports if o.class_name == "Package" and not o.outer}
        self.intrinsic = {o.path.lower() for p in udk.packages.values() for o in p.imports if o.class_name == "Class"}      # some only exist in C++
        self.names = {(o.class_name, o.name.lower()): o for p in udk.packages.values() for o in p.exports if o.class_name in ("Class", "Enum", "ScriptStruct")}      # class names are unique across packages
        self.filtered = {}                              # path in lower case: class that `drop` removes
        todo = [c for p in self.own for c in game.classes(p) if not compiler_made(c.name) and ("Class", c.name.lower()) not in self.names]
        if drop:
            new = todo + [c for p in game.packages.values() if p not in self.own for c in game.classes(p) if ("Class", c.name.lower()) not in self.names and not compiler_made(c.name)]
            bases = {x.object.path.lower() for c in new if c.name.lower() not in drop for x in game.chain(c)[1:]}
            self.filtered = {c.object.path.lower(): c for c in new if c.name.lower() in drop and c.object.path.lower() not in bases}
            todo = [c for c in todo if c.object.path.lower() not in self.filtered]
        while todo:
            c = todo.pop()
            if c.object.path.lower() in self.written: continue
            self.written[c.object.path.lower()] = c
            for o in self._needs(c): todo += self._add(o)
        self.parents = [c.name for c in self.written.values() if c.name.lower() in drop]
        self.filtered_names = {c.name.lower() for c in self.filtered.values()}
        # A struct that has lost all of its variables goes as well: UDK warns about it, and nobody could fill it in
        while empty := [k for k, f in self.moved.items() if drop and isinstance(f, Struct) and not f.super and f.all(Property) and not any(self._usable(p, ()) for p in f.all(Property))]:
            for k in empty: self.filtered_names.add(self.moved.pop(k).name.lower())
        self.elsewhere = [c.object.path for p in self.own for c in game.classes(p) if ("Class", c.name.lower()) in self.names]
        self.untangled = self.untangle()

    def _needs(self, c):
        """The types that a class can't do without. Those that only functions use don't count: the functions can go."""
        if c.super: yield c.super
        yield from c.interfaces
        for s in (c, *c.all(Struct)):
            if s is not c and s.super: yield s.super
            for p in s.all(Property): yield from self._types(p)

    @staticmethod
    def _types(p):
        if p.inner: return Target._types(p.inner)
        o = p.refers_to
        if p.kind == "DelegateProperty": o = o and o.outer
        return [x for x in (p.meta_class if p.kind == "ClassProperty" else o, p.size_enum) if x]

    def _add(self, o):
        """Whatever UDK lacks gets written, if the game's packages have it. Gives the classes to look at next."""
        o = self.game.resolve(o)
        if not o or self.has(o): return []
        home = o.outer if o.outer and o.outer.class_name == "Class" else None
        if o.path.lower() in self.filtered or o.class_name != "Class" and not home: return []
        if o.class_name == "Class" or home.path.lower() not in self.filtered and not self.udk.paths.get(home.path.lower()): return self._read(home if o.class_name != "Class" else o)
        if any(f.name.lower() == o.name.lower() and f.object.package is o.package for f in self.moved.values()):
            self.unreadable[o.path] = "another class has a type with this name, and both would have to move"; return []
        if not (found := self._read(o)): return []
        f = self.moved[o.path.lower()] = found[0]; out = []
        if isinstance(f, Struct):
            for x in ([f.super] if f.super else []) + [t for p in f.all(Property) for t in self._types(p)]: out += self._add(x)
        return out

    def _read(self, o):
        """[what it is], or nothing if it can't be read. Then everything that uses it becomes a comment."""
        if f := self.game.field(o): return [f]
        self.unreadable[o.path] = self.game.errors.get(o.path, "it's empty" if o.body and not o.body[1] else f"it's a {o.class_name}"); return []

    def orphans(self):
        """Written classes whose parent class won't exist. UDK can't compile those."""
        return [(c.name, c.super.name) for c in self.written.values() if c.super and not self.has(c.super)]

    # ------------------------------------------------------------------ questions of the Writer

    def has(self, o):
        """Whether a class, enum or struct exists once everything is compiled."""
        path = o.path.lower()
        if path in self.written or path in self.moved or path in self.udk.paths or path in self.intrinsic: return True
        if (o.class_name, o.name.lower()) in self.names: return True
        if o.class_name in ("Enum", "ScriptStruct"): return bool(o.outer) and o.outer.path.lower() in self.written
        return False

    def has_delegate(self, o, _seen=()):
        """Whether a callback type will exist. The game has added some to UDK's classes, and its compiler also makes some of plain functions."""
        path = o.path.lower(); f = self.udk.field(self.udk.paths.get(path))
        if not f and o.outer and o.outer.path.lower() in self.written:
            f = self.game.field(o)
            if f and path not in _seen and not all(self._usable(p, (*_seen, path)) for p in f.all(Property) if p.flags & PARAMETER): return False         # it's a comment itself
        return isinstance(f, Function) and bool(f.flags & 0x100000)

    def _usable(self, p, seen):
        if p.inner: return self._usable(p.inner, seen)
        if p.kind == "DelegateProperty" and p.refers_to and not self.has_delegate(p.refers_to, seen): return False
        return all(map(self.has, self._types(p)))

    def field(self, o):
        """UDK's version of something if it has one, otherwise the game's."""
        if not o: return None
        return self.udk.field(self.udk.paths.get(o.path.lower()) or self.elsewhere_in_udk(o)) or (self.game.field(o) if self.has(o) else None)

    def elsewhere_in_udk(self, o):
        """UDK can have an enum or struct in another class than the game."""
        path = o.path.lower()
        if o.class_name not in ("Enum", "ScriptStruct") or path in self.udk.paths or path in self.moved: return None
        if o.outer and o.outer.path.lower() in self.written: return None
        return self.names.get((o.class_name, o.name.lower()))

    def chain(self, c):
        out = []; c = c and (self.field(c.object) or c)
        while c and c not in out: out.append(c); c = self.field(c.super)
        return out

    def member(self, struct, name):
        return next((p for s in self.chain(struct) for p in s.all(Property) if p.name.lower() == name.lower()), None)

    def has_value(self, enum, value):
        e = self.field(enum); return e is None or value.lower() in (v.lower() for v in e.values)

    def has_asset(self, o): return o.is_import and o.path.lower().split(".")[0] in self.assets

    def can_implement(self, c, interface):
        """UDK insists on every function of an interface. Its own version can have some that the game's class lacks.
        Native interfaces are only for native classes. And UDK can't follow what an interface of another package depends on."""
        i = self.field(interface)
        if not i or i.object.package in self.udk.packages.values() and i.object.flags & NATIVE: return False
        if i.object.package.title.lower() != c.object.package.title.lower() and self.depends_on(i): return False
        have = {f.name.lower() for x in self.chain(c) for f in x.all(Function)}
        return all(f.name.lower() in have for x in self.chain(i) for f in x.all(Function))

    def ordered(self, structs):
        """Those that others contain come first."""
        out = []
        def add(s):
            if s in out: return
            for o in ([s.super] if s.super else []) + [t for p in s.all(Property) for t in self._types(p)]:
                if (f := self.moved.get(o.path.lower())) and f is not s and f in structs: add(f)
            out.append(s)
        for s in structs: add(s)
        return out

    def scope(self, struct, cls):
        """What to write in front of the parent of a struct: UDK only finds it by itself in the same class or a parent class."""
        path = struct.super.path.lower(); parent = self.elsewhere_in_udk(struct.super) or struct.super
        if path in self.moved:
            if not cls and path.split(".")[0] == struct.object.path.lower().split(".")[0]: return ""
            return self.types_name(parent.path.split(".")[0]) + "."
        home = parent.outer
        if not home or home.name == "Object" or cls and home.name.lower() in {c.name.lower() for c in self.chain(cls)}: return ""
        return home.name + "."

    def types_name(self, package):
        """The class for added enums and structs. UDK or the game can already have one called _Types_<Package>."""
        for end in ("", "_New", *(f"_New{i}" for i in range(2, 100))):
            path = f"{package}._Types_{package}{end}".lower()
            if path not in self.udk.paths and path not in self.written: return f"_Types_{package}{end}"

    def circles(self):
        """Groups of written classes that UDK would have to read before each other."""
        after = {}
        for path, c in self.written.items():
            home = path.split(".")[0] + "."
            after[c.name.lower()] = [d.lower() for d in self.depends_on(c)] + ([c.super.name.lower()] if c.super and c.super.path.lower() in self.written and c.super.path.lower().startswith(home) else [])
        done, out = set(), []
        def visit(n, path):
            if n in path: out.append(path[path.index(n):]); return
            if n in done or n not in after: return
            for d in after[n]: visit(d, path + [n])
            done.add(n)
        for n in after: visit(n, [])
        return out

    def untangle(self):
        """Resolves circles by moving the enums and structs behind them to the _Types_ class of the package."""
        for f in list(self.moved.values()): self._with_its_types(f)
        names = {c.name.lower(): c for c in self.written.values()}; notes = []
        for _ in range(50):
            circles = self.circles()
            if not circles: break
            before = len(self.moved) + len(self.loose)
            for circle in circles:
                edges = [(names[a], b, self._uses(names[a])[b]) for a, b in zip(circle, circle[1:] + circle[:1]) if b in self._uses(names[a])]
                if not edges: continue
                c, other, types = min(edges, key=lambda e: len(e[2]))
                if types: notes.append(f"{c.name} and {names[other].name}: {', '.join(t.name for t in types)} moved")
                else: notes.append(f"{c.name} and {names[other].name}: only callbacks"); self.loose.add((c.name.lower(), other))
                for t in types:
                    if f := self.game.field(t): self.moved[t.path.lower()] = f; self._with_its_types(f)
            if len(self.moved) + len(self.loose) == before: break
        return notes

    def _with_its_types(self, f):
        """A type in a _Types_ class can't need one that's still in a written class of the package."""
        if not isinstance(f, Struct): return
        for o in ([f.super] if f.super else []) + [t for p in f.all(Property) if p.kind != "DelegateProperty" for t in self._types(p)]:
            o = self.game.resolve(o); path = o.path.lower() if o else ""
            if not o or o.class_name == "Class" or path in self.moved or not o.outer or o.outer.path.lower() not in self.written: continue
            if path.split(".")[0] == f.object.path.lower().split(".")[0] and (g := self.game.field(o)): self.moved[path] = g; self._with_its_types(g)

    def depends_on(self, c):
        """Classes of the same package whose enums, structs or delegates this one uses: UDK has to read those first."""
        return [self.titles.get(n, n) for n in self._uses(c) if (c.name.lower(), n) not in self.loose]

    def types_depend_on(self, package, found):
        """The same for the _Types_ class of a package, which only has the enums and structs in `found`."""
        own = self.types_name(package).lower()
        return [self.titles.get(n, n) for n in self._uses(None, package, found) if n != own]

    def _uses(self, c, package=None, found=()):
        """{name of such a class in lower case: [the enums and structs]}. An empty list means only delegates."""
        out, package = {}, (package or c.object.package.title).lower()
        parents = {x.object.path.lower() for x in self.chain(c)} if c else set()
        def use(o, delegate=False):
            if not o: return
            o = self.elsewhere_in_udk(o) or o
            path = o.path.lower(); home = o.outer
            if path in self.moved: name = self.types_name(o.path.split(".")[0]); where = path.split(".")[0]
            elif home and home.class_name == "Class" and (o.class_name in ("Enum", "ScriptStruct") or delegate):
                if home.path.lower() in parents: return
                name, where = home.name, home.path.split(".")[0].lower()
            else: return
            if where != package or path not in self.moved and home.path.lower() in self.filtered: return
            self.titles[name.lower()] = name; found = out.setdefault(name.lower(), [])
            if not delegate and o not in found: found.append(o)
        def variable(p):
            if p.inner: return variable(p.inner)
            if p.kind in ("ByteProperty", "StructProperty", "DelegateProperty"): use(p.refers_to, p.kind == "DelegateProperty")
            use(p.size_enum)
        def struct(s):
            for x in s.children:
                if type(x) is Property: variable(x)
                elif isinstance(x, (Struct, State)) and not isinstance(x, Class) and x.object.path.lower() not in self.moved: use(x.super if type(x) is Struct else None); struct(x)
        for s in [c] if c else [f for f in found if isinstance(f, Struct)]:
            if not c: use(s.super)
            struct(s)
        return out
