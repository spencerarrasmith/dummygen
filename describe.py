"""Everything about the game's classes as JSON, complete and without regard for UDK, and what changed between two of those."""
from .package import Object
from .script import PARAMETER, Class, Enum, Function, Property, Struct
from .uc import CLASS, Unknown, words


def describe(world, writer):
    """`writer` is a Writer without a target. It gives the types their names."""
    out = {"packages": {p.title: [p.version, p.licensee, p.engine] for p in world.packages.values()}, "classes": {}, "structs": {}, "enums": {}}
    for package in world.packages.values():
        for o in package.exports:
            f = world.field(o)
            if isinstance(f, Enum): out["enums"][o.path] = f.values
            elif type(f) is Struct:
                out["structs"][o.path] = _filled(super=f.super and f.super.path, variables=_variables(f, writer), defaults=_values(world.struct_defaults(f)))
            elif isinstance(f, Class):
                default = world.resolve(f.default)
                out["classes"][o.path] = _filled(
                    super=f.super and f.super.path, flags=words(f.flags, CLASS) + ["placeable"] * bool(f.flags & 0x200), interfaces=[i.path for i in f.interfaces],
                    variables=_variables(f, writer), functions=[writer.function(g, f.name).split("\n")[-1].removesuffix(" {}").rstrip(";") for g in reversed(f.all(Function))],
                    defaults=_values(world.defaults(default)) if default else {}, objects=_objects(world, default) if default else {})
    return out


def _filled(**parts): return {k: v for k, v in parts.items() if v}


def _variables(s, writer):
    """{name: [type, category or None, modifiers, size of a static array]}, short of what's empty at the end"""
    out = {}
    for p in s.all(Property):
        if p.flags & PARAMETER or p.name.startswith("__"): continue
        entry = [writer.type(p, ""), p.category if p.flags & 1 else None, writer.modifiers(p), p.size if p.size > 1 else 0]
        while not entry[-1]: entry.pop()
        out[p.name] = entry
    return out


def _values(values): return {f"{n}[{i}]" if i else n: _value(v) for (n, i), v in values.items()}


def _value(v):
    if isinstance(v, dict): return _values(v)
    if isinstance(v, list): return [_value(x) for x in v]
    if isinstance(v, Object): return {"object": f"{v.class_name}'{v.path}'"}
    if isinstance(v, Unknown): return None
    if isinstance(v, float): return float(f"{v:.7g}") if v == v and abs(v) != float("inf") else 0.0
    return v


def _objects(world, default):
    return {o.name: _filled(**{"class": o.class_name}, archetype=o.archetype and o.archetype.path, defaults=_values(world.defaults(o)), objects=_objects(world, o))
            for o in world.inside(default)}


def changes(old, new):
    """Lines of Markdown."""
    out = []
    for kind in ("classes", "structs", "enums"):
        a, b = old[kind], new[kind]
        if added := sorted(b.keys() - a.keys()): out += [f"## New {kind}", "", *(f"- `{n}`" for n in added), ""]
        if gone := sorted(a.keys() - b.keys()): out += [f"## Removed {kind}", "", *(f"- `{n}`" for n in gone), ""]
        lines = []
        for n in sorted(a.keys() & b.keys()):
            if a[n] == b[n]: continue
            if kind == "enums": parts = _listed("", a[n], b[n]) or ["  - the order of its values"]
            else:
                parts = [f"  - extends `{b[n].get('super')}` instead of `{a[n].get('super')}`"] * (a[n].get("super") != b[n].get("super"))
                x, y = a[n].get("variables", {}), b[n].get("variables", {})
                parts += _listed("", x, y) + [f"  - `{v}`: `{y[v][0]}` instead of `{x[v][0]}`" for v in x if v in y and x[v][0] != y[v][0]]
                parts += _listed("function ", a[n].get("functions", []), b[n].get("functions", []))
                x, y = a[n].get("defaults", {}), b[n].get("defaults", {})
                parts += [f"  - default of `{v}`: `{y.get(v, 'inherited')}` instead of `{x.get(v, 'inherited')}`" for v in {**x, **y} if x.get(v) != y.get(v)]
            if parts: lines += [f"- `{n}`", *parts]
        if lines: out += [f"## Changed {kind}", "", *lines, ""]
    return out or ["Nothing has changed."]


def _listed(what, a, b): return [f"  - new {what}`{n}`" for n in b if n not in a] + [f"  - removed {what}`{n}`" for n in a if n not in b]
