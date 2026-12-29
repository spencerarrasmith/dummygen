"""Generates every class of compiled packages again and compares the declarations with the sources they were compiled from.

    python tests/roundtrip.py <folder with .u files> <Development/Src>

Every difference has to be explained by something that the compiler adds or doesn't store. Prints the others, and the
default values that UDK didn't take from the sources. Those are usually mistakes in hand-written files.
"""
import re
import sys
from collections import Counter
from pathlib import Path

sys.path[:0] = [str(Path(__file__).parents[2]), str(Path(__file__).parent)]          # the folder that dummygen is in, and this one
from declarations import read, strip
from dummygen.uc import Writer
from dummygen.world import World

PACKAGES = {"core", "engine", "gfxui", "akaudio", "projectx", "tagame"}        # others in the folder are ignored
# Not in a compiled package at all
LOST = {"protected", "public", "virtual", "noexportheader", "noexport", "forcescriptorder", "dependson", "inherits", "allowabstract", "crosslevel"}
# Of a variable: written or not, the compiler stores the same
IMPLIED = {"export", "editinline", "instanced", "init", "const"}
INHERITED = {"hidecategories", "showcategories", "autoexpandcategories", "autocollapsecategories", "editinlinenew", "collapsecategories",
             "config", "transient", "perobjectconfig", "placeable", "notplaceable", "dontcollapsecategories", "native"}


def compare(a, b, constants):
    """Yields (kind, name) for each difference that has no explanation. `a` is the source."""
    if a["base"] != b["base"] and "interface" not in (a["base"], b["base"], a["name"]): yield "base class", b["base"]
    for o in a["options"].keys() | b["options"].keys():
        x, y = a["options"].get(o), b["options"].get(o)
        if x != y and o not in LOST and not (o in INHERITED and (y is None or y <= (x or set()) or o == "native")): yield "class option", f"{o} {x} {y}"
    for part in ("consts", "enums", "structs", "vars", "functions", "states"):
        x, y = a[part], b[part]
        if part in ("consts", "enums") and a["includes"]: x = {**y, **x}         # an `include file adds more
        for n in x.keys() - y.keys(): yield f"{part} missing", n
        for n in y.keys() - x.keys(): yield f"{part} added", n
        for n in x.keys() & y.keys():
            if part == "vars": yield from variable(n, x[n], y[n], constants)
            elif part == "enums" and [v for v in x[n] if not v.endswith("_max")] != [v for v in y[n] if not v.endswith("_max")]: yield "enum values", n
            elif part == "consts" and x[n].strip("'\"") != y[n].strip("'\""): yield "const value", f"{n} {x[n]} {y[n]}"
            elif part == "structs":
                if x[n][1] != y[n][1]: yield "struct base", n
                if odd := (x[n][0] ^ y[n][0]) - {"atomic", "atomicwhencooked"}: yield "struct modifier", f"{n} {set(odd)}"
                if x[n][2].keys() != y[n][2].keys(): yield "struct members", f"{n} {x[n][2].keys() ^ y[n][2].keys()}"
                for v in x[n][2].keys() & y[n][2].keys(): yield from variable(f"{n}.{v}", x[n][2][v], y[n][2][v], constants)
            elif part == "functions": yield from function(n, x[n], y[n], constants)
            elif part == "states":
                if x[n][:2] != y[n][:2]: yield "state", n
                for f in x[n][2].keys() & y[n][2].keys(): yield from function(f"{n}.{f}", x[n][2][f], y[n][2][f], constants)


def plain(kind): return kind.replace("class<object>", "class")


def size(text, constants): return "an enum" if text.endswith("_max") or text and text[0] == "e" else constants.get(text, text)


def variable(n, x, y, constants):
    if plain(x[0]) != plain(y[0]): yield "type", f"{n} {x[0]} {y[0]}"
    if size(x[1], constants) != size(y[1], constants): yield "array size", f"{n} {x[1]} {y[1]}"
    if x[3] != y[3] and "interp" not in x[2]: yield "category", f"{n} {x[3]} {y[3]}"
    if "array<pointer>" == x[0]: return                 # what's inside of <> isn't written again
    if odd := (x[2] ^ y[2]) - LOST - IMPLIED: yield "modifier", f"{n} {set(odd)}"


def function(n, x, y, constants):
    if plain(x[1]) != plain(y[1]): yield "result", f"{n} {x[1]} {y[1]}"
    odd = {m for m in (x[0] ^ y[0]) - LOST if m not in ("const", "init")}
    if "private" in x[0]: odd.discard("final")
    if "client" in x[0]: odd.discard("simulated")
    if odd: yield "function modifier", f"{n} {odd}"
    p, q = ([(plain(k), v, size(s, constants), m - {"optional", "const"}) for k, v, s, m in z[2]] for z in (x, y))     # a default makes it optional
    if p != q: yield "parameters", f"{n} {[z for z in zip(p, q) if z[0] != z[1]]}"


def assignments(text, constants={}):
    """{(object, name, index): value} of defaultproperties. Only those with one value or a simple struct."""
    text = strip(text)
    for n, v in constants.items(): text = re.sub(rf"(?<==)(\s*){n}\b", rf"\g<1>{v}", text, flags=re.I) if n in text.lower() else text
    m = re.search(r"^\s*defaultproperties\s*\{", text, re.M | re.I); out, inside = {}, []
    if not m: return out
    text = text[m.end():]; text = text[:e.start()] if (e := re.search(r"^\s*\}", text, re.M)) else text
    text = re.sub(r"\{\s*\((.*?)\)\s*\}", lambda m: "(" + re.sub(r"\s+", " ", m[1]) + ")", text, flags=re.S)       # {( a value on several lines )}
    text = re.sub(r"=\s*\n?\s*\(([^()=]*=[^()]*)\n\s*\)", lambda m: "=(" + re.sub(r"\s+", " ", m[1]) + ")", text)
    for line in text.splitlines():
        line = line.strip().rstrip(";").strip()
        if m := re.match(r"begin\s+object\b.*?\bname\s*=\s*(\w+)", line, re.I): inside.append(m[1].lower())
        elif re.match(r"end\s+object", line, re.I): inside = inside[:-1]
        elif m := re.match(r"(\w+)\s*(?:[\[(]\s*(\d+)\s*[\])])?\s*=\s*(.+)$", line): out[tuple(inside), m[1].lower(), int(m[2] or 0)] = m[3].strip()
    return out


def alike(a, b):
    a, b = a.strip(), b.strip()
    if a.startswith("(") and b.startswith("("):
        parts = [dict(p.split("=", 1) for p in re.findall(r"\w+(?:[\[(]\d+[\])])?\s*=\s*[^,()]+", x)) for x in (a.lower(), b.lower())]
        return all(k.strip() not in {j.strip(): 0 for j in parts[1]} or alike(v, {j.strip(): w for j, w in parts[1].items()}[k.strip()]) for k, v in parts[0].items())
    if re.fullmatch(r"0x[0-9a-f]+", a.lower()): a = str((int(a, 16) + 2**31) % 2**32 - 2**31)
    if a.startswith("(") and b in ("0", "None") and not re.search(r"=\s*[^0fn\"\s][^,()]*|[1-9]", re.sub(r"=\s*(false|none|0*\.?0*f?)\s*(?=[,)])", "=0", a, flags=re.I)): return True
    try: x, y = (float(re.sub(r"(?<=[\d.])f$", "", z.lower())) if not z.lower().startswith("0x") else int(z, 16) for z in (a, b)); return abs(x - y) <= 1e-6 * max(1, abs(x))
    except ValueError: pass
    a, b = (re.sub(r"[\"\s]", "", z.lower()) for z in (a, b)); names = [re.split(r"[.']", z.strip("'"))[-1] for z in (a, b)]
    return a == b or names[0] == names[1] or {a, b} in ({"true", "1"}, {"false", "0"}, {"", "none"})


def defaults(text, generated, writer, c, constants):
    """Yields what the source assigns and the generated class neither has nor inherits. The first item of the result is a count."""
    world = writer.world; a, b = assignments(text, constants), assignments(generated); default = world.resolve(c.default); objects = {(): (c, default)}
    def add(path, o):
        for i in world.inside(o): objects.setdefault((*path, i.name.lower()), (world.field(i.cls), i)); add((*path, i.name.lower()), i)
    add((), default)
    def effective(o, cls):
        if not o or o is default: return world.class_defaults(cls)
        base = world.resolve(o.archetype); return {**(effective(base, world.field(base.cls)) if base else world.class_defaults(cls) if cls else {}), **world.defaults(o)}
    for (inside, name, index), value in a.items():
        yield None
        cls, o = objects.get(inside, (None, None))
        if (inside, name, index) in b:
            if not alike(value, b[inside, name, index]): yield f"{inside} {name}({index}) = {value}, not {b[inside, name, index]}"
            continue
        if not cls: yield f"{inside} isn't there"; continue
        p = world.member(cls, name)
        if not p: yield f"{name} isn't a variable"; continue
        if p.flags & 0xC000: continue                   # from an .ini or localization file
        array = p.kind == "ArrayProperty"
        have = next((v for (n, i), v in effective(o, cls).items() if n.lower() == name and i == (0 if array else index)), None)
        if array and have is not None: have = have[index] if index < len(have) else None
        got = writer.value(have, p, o)[0] if have is not None else {"BoolProperty": "false", "StrProperty": '""'}.get(p.kind, "None" if p.kind not in ("IntProperty", "FloatProperty", "ByteProperty", "StructProperty") else "0")
        if not alike(value, got) and not (have is None and re.fullmatch(r"[\w.]+", value) and p.kind == "ByteProperty") and value != "()": yield f"{inside} {name}({index}) = {value}, inherited {got}"


def main(compiled, sources):
    world = World.load(sorted(f for f in Path(compiled).glob("*.u") if f.stem.lower() in PACKAGES)); writer = Writer(world); totals, odd, lost = Counter(), Counter(), 0
    files = {f.stem.lower(): f for f in Path(sources).rglob("*.uc") if f.parts[-3].lower() in PACKAGES}; parsed = {n: read(f.read_text("latin-1")) for n, f in files.items()}
    constants = {n: v for p in parsed.values() for n, v in p["consts"].items()}
    for package in world.packages.values():
        for c in world.classes(package):
            if c.name.lower() not in files: print(f"{c.name}: no source"); odd["no source"] += 1; continue
            a, b = parsed[c.name.lower()], read(writer.cls(c)); totals["classes"] += 1
            for part in ("consts", "enums", "structs", "vars", "functions", "states"): totals[part] += len(a[part])
            totals["struct members"] += sum(len(s[2]) for s in a["structs"].values())
            for what in defaults(files[c.name.lower()].read_text("latin-1"), writer.cls(c), writer, c, constants):
                if what: lost += 1; print(f"{c.name}: UDK didn't store {what}")
                else: totals["default values"] += 1
            for kind, what in compare(a, b, constants):
                if kind == "class option" and c.super and not world.field(c.super): continue        # its package isn't there
                if kind == "vars missing" and f"{c.object.path}.{what}".lower() in world.paths: print(f"{c.name}: {what} was compiled, but the class doesn't list it"); continue
                odd[kind] += 1; print(f"{c.name}: {kind}: {what}")
    print("compared:", ", ".join(f"{n:,} {k}" for k, n in totals.items()))
    print(f"{lost} default values that UDK rejected or never stores"); print("unexplained:", dict(odd) or "none")
    return bool(odd)


if __name__ == "__main__": sys.exit(main(*sys.argv[1:]))
