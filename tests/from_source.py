"""Runs a filter on classes that were generated earlier, without the game's packages: only declarations, no default values.

    python tests/from_source.py <generated folder> <UDKGame/Script> <list.csv> <output folder>
"""
import re
import sys
from pathlib import Path

sys.path[:0] = [str(Path(__file__).parents[2]), str(Path(__file__).parent)]          # the folder that dummygen is in, and this one
from declarations import read, strip

from dummygen.__main__ import packages
from dummygen.filter import Filter
from dummygen.package import Object
from dummygen.script import PARAMETER, RETURN, Class, Enum, Function, Property, Struct
from dummygen.target import Target
from dummygen.uc import PUBLIC, Writer
from dummygen.world import World

KINDS = {"bool": "Bool", "int": "Int", "float": "Float", "string": "Str", "name": "Name", "qword": "QWord", "byte": "Byte", "delegate": "Delegate"}


class Fake:
    """A package with only what World and Target ask for."""
    data, flags, version, licensee, imports = b"", 0, 868, 0, ()
    def __init__(self, title): self.title, self.exports = title, []
    def object(self, i): return self.exports[i - 1] if i else None
    def add(self, name, kind, outer=None):
        self.exports.append(Object(self, len(self.exports) + 1, name, kind, outer.index if outer else 0, flags=PUBLIC, body=(0, 1))); return self.exports[-1]


class NoDefaults(World):
    def _attempt(self, o, read): return {} if isinstance(o.package, Fake) else super()._attempt(o, read)


def build(folder, udk):
    files = {f: read(f.read_text("latin-1")) for f in sorted(Path(folder).glob("*/Classes/*.uc"))}; fakes, objects, types, fields = {}, {}, {}, []
    for p in udk.packages.values():
        for o in p.exports:
            if o.class_name == "Class": objects.setdefault(o.name.lower(), o)
            elif o.class_name in ("Enum", "ScriptStruct"): types.setdefault(o.name.lower(), []).append(o)
    for f, d in files.items():
        p = fakes.setdefault(f.parts[-3], Fake(f.parts[-3])); objects[f.stem.lower()] = o = p.add(f.stem, "Class"); d["object"] = o
        for part, kind in (("enums", "Enum"), ("structs", "ScriptStruct")):
            for n in d[part]: x = p.add(n, kind, o); types.setdefault(n, []).insert(0, x); d[part, n] = x
        for n, (mods, _, _) in d["functions"].items(): d["functions", n] = p.add(n, "Function", o)
    def find(name, home):                               # the same class first, then the same package
        found = types.get(name, []); return min(found, key=lambda o: (o.outer is not home, o.package is not home.package)) if found else None
    def variable(owner, home, name, kind, size, flags, callbacks):
        p = Property(owner.package.add(name, "Property", owner), flags=flags, size=2 if size else 1)
        if size and (e := find(size, home)): p.size_enum = e
        base, _, inner = kind.partition("<"); inner = inner[:-1]
        if base == "array": p.kind = "ArrayProperty"; p.inner = variable(owner, home, name, inner, "", 0, callbacks)
        elif base == "class": p.kind = "ClassProperty"; p.meta_class = objects.get(inner)
        elif base == "delegate" and inner:
            p.kind = "DelegateProperty"; cls = callbacks.get(inner, home.name).lower()
            while cls and cls in files_by and inner not in files_by[cls]["functions"]: cls = files_by[cls]["base"]
            p.refers_to = files_by[cls]["functions", inner] if cls in files_by else None
        elif base in KINDS: p.kind = KINDS[base] + "Property"
        elif t := find(base, home): p.kind = "ByteProperty" if t.class_name == "Enum" else "StructProperty"; p.refers_to = t
        elif base in objects: p.kind = "ObjectProperty"; p.refers_to = objects[base]
        else: p.kind = "ObjectProperty"; p.refers_to = objects["object"]; unknown.add(base)
        return p
    files_by = {f.stem.lower(): d for f, d in files.items()}; unknown = set()
    for f, d in files.items():
        o = d["object"]; text = strip(f.read_text("latin-1")); callbacks = {b.lower(): a for a, b in re.findall(r"delegate<(\w+)\.(\w+)>", text)}
        flags = 0x1 if "abstract" in d["options"] else 0
        if re.search(r"^interface ", text, re.M): flags |= 0x4000
        c = Class(o, super=objects.get(d["base"] or ("interface" if flags & 0x4000 else "object")), flags=flags); fields.append(c)
        c.interfaces = [objects[i] for i in d["options"].get("implements", ()) if i in objects]
        c.children += [Enum(d["enums", n], values=v) for n, v in d["enums"].items()]
        for n, (_, base, members) in d["structs"].items():
            s = Struct(d["structs", n], super=find(base, o) if base else None); c.children.append(s)
            s.children = [variable(s.object, o, m, v[0], v[1], v[3] is not None, callbacks) for m, v in members.items()]
        c.children += [variable(o, o, n, v[0], v[1], v[3] is not None, callbacks) for n, v in d["vars"].items()]
        for n, (mods, result, parameters) in d["functions"].items():
            g = Function(d["functions", n], flags=0x100000 if "delegate" in mods else 0, friendly_name=n); c.children.append(g)
            g.children = [variable(g.object, o, m, k, size, PARAMETER, callbacks) for k, m, size, _ in parameters]
            if result: g.children.append(variable(g.object, o, "ReturnValue", result, "", PARAMETER | RETURN, callbacks))
    world = NoDefaults(list(fakes.values())); world.fallback = udk
    for c in fields: world._remember(c)
    if unknown: print("types that weren't found, taken as Object:", *sorted(unknown))
    return world


def main(generated, script, chosen, out):
    udk = packages([script], udk=True); game = build(generated, udk); chosen = Filter(chosen); target = Target(game, udk, chosen.drop); writer = Writer(game, target, {})
    for package, name, text in [(c.object.package.title, c.name, writer.cls(c)) for c in target.written.values()] + [
            (p, target.types_name(p), writer.types(p, [f for f in target.moved.values() if f.object.package.title == p])) for p in sorted({f.object.package.title for f in target.moved.values()})]:
        folder = Path(out) / package / "Classes"; folder.mkdir(parents=True, exist_ok=True); (folder / f"{name}.uc").write_text(text, "latin-1", "replace")
    print(*chosen.report(target, writer), sep="\n"); print(len(target.written), "classes;", len(target.moved), "types moved;", "orphans", target.orphans(), "circles", target.circles(), "untangled", target.untangled, "unreadable", target.unreadable)
    print(writer.left_out.most_common(12))


if __name__ == "__main__": main(*sys.argv[1:])
