"""Looks for what UDK's compiler would reject in generated files, without UDK.

    python tests/check_output.py <generated folder> <Development/Src>

Every type has to exist and be compiled before it's used, no variable may be declared twice, classes mustn't need each other in a
circle, and what only native classes can have mustn't be there.
"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from declarations import read, strip

BASIC = {"int", "float", "bool", "byte", "string", "name", "class", "pointer", "qword", "double", "map", "delegate", "object", "array", "button", "", "`"}
# Without a source file, because they only exist in C++
CPP = {"staticmesh", "level", "world", "model", "package", "levelbase", "polys", "font", "lightmaptexture2d", "shadowmap2d", "shadowmap1d", "shadowmaptexture2d", "netconnection"}


def load(root, skip=None):
    """{class: (package, declarations)}. With `skip`, these are UDK's own files: what can't be parsed there only counts as a name."""
    out = {}
    for f in Path(root).rglob("*.uc"):
        package = f.parts[-3].lower()
        if package in (skip or ()): continue
        try: out[f.stem.lower()] = package, read(f.read_text("latin-1"))
        except (IndexError, AssertionError, SyntaxError):
            if skip is None: raise
            out[f.stem.lower()] = package, read("")
    return out


def main(generated, sources):
    new = load(generated); old = load(sources, {p for p, _ in new.values()} - {"core", "engine", "gfxui"}); every = {**old, **new}; problems = []
    types = BASIC | CPP | every.keys() | {n for _, c in every.values() for part in ("structs", "enums") for n in c[part]}
    home = {}
    for n, (_, c) in every.items():
        for t in (*c["structs"], *c["enums"]): home.setdefault(t, []).append(n)
    def chain(n):
        while n in every: yield n; n = every[n][1]["base"]
    for name, (package, c) in new.items():
        if c["base"] and c["base"] not in types: problems.append(f"{name}: extends {c['base']}, which doesn't exist")
        members = [(n, v[0]) for n, v in c["vars"].items()] + [(f"{s}.{n}", v[0]) for s, x in c["structs"].items() for n, v in x[2].items()]
        members += [(f"{n}()", k) for n, f in c["functions"].items() for k in (f[1], *(p[0] for p in f[2]))]
        for n, kind in members:
            if kind.startswith("delegate<"): continue
            if odd := [w for w in re.findall(r"\w+", kind) if w not in types]: problems.append(f"{name}.{n}: {odd[0]} doesn't exist")
        for b in list(chain(name))[1:]:
            if twice := c["vars"].keys() & every[b][1]["vars"].keys(): problems.append(f"{name}: {b} already has {', '.join(twice)}")
            if twice := {f for f in c["functions"] if f in every[b][1]["functions"]}: problems.append(f"{name}: overrides {', '.join(twice)} of {b}")
    for f in Path(generated).rglob("*.uc"):
        for i, line in enumerate(f.read_text("latin-1").splitlines(), 1):
            if re.match(r"\s*var\b[^;]*\bnative\b", line): problems.append(f"{f.name}({i}): native variable in a class that isn't native")
            if re.search(r"/\*.*//.*\*/", line): problems.append(f"{f.name}({i}): UDK overlooks the end of this comment")
            if re.search(r"[(,<]\s*(\w+ )*\? \w|<\?>|^\s*var\b[^\"]*\? \w", line) and not line.strip().startswith("//"): problems.append(f"{f.name}({i}): unknown type")
            if re.match(r"[^/]*\b(function|event) coerce\b", line): problems.append(f"{f.name}({i}): only native functions can have a coerce result")
    for name, (package, c) in new.items():
        before, todo = set(), [name]
        while todo:
            if (n := todo.pop()) in before or n not in every: continue
            before.add(n); todo += [every[n][1]["base"], *every[n][1]["options"].get("dependson", ()), *every[n][1]["options"].get("implements", ())]
        kinds = [v[0] for v in c["vars"].values()] + [v[0] for x in c["structs"].values() for v in x[2].values()] + [k for f in c["functions"].values() for k in (f[1], *(p[0] for p in f[2]))]
        for word in {w for k in kinds if not k.startswith("delegate<") for w in re.findall(r"\w+", k)}:
            homes = home.get(word, ())
            if homes and word not in every and not before & set(homes) and all(every[h][0] == package for h in homes): problems.append(f"{name}: {word} of {homes[0]} isn't compiled before it")
    callbacks = {f.stem.lower(): {n.lower() for n in re.findall(r"(?im)^\s*(?:\w+\s+)*?delegate\b(?:[^(;]*\W)?(\w+)\s*\(", f.read_text("latin-1"))}
                 for root in (sources, generated) for f in Path(root).rglob("*.uc")}
    for f in Path(generated).rglob("*.uc"):
        for ref in sorted(set(re.findall(r"delegate<([\w.]+)>", "\n".join(l for l in f.read_text("latin-1").splitlines() if not l.strip().startswith("//"))))):
            cls, _, n = ref.lower().rpartition(".")
            if not any(n in callbacks.get(k, ()) for k in chain(cls or f.stem.lower())): problems.append(f"{f.name}: there's no callback type {ref}")
    for name, (_, c) in new.items():
        f = next(Path(generated).rglob(f"{name}.uc"), None) or next(f for f in Path(generated).rglob("*.uc") if f.stem.lower() == name)
        for parent in re.findall(r"(?im)^struct\b[^{;\n]*\bextends (\S+)", f.read_text("latin-1")):
            cls, _, s = parent.lower().rpartition(".")
            if not any(s in every[k][1]["structs"] for k in chain(cls or name)): problems.append(f"{name}: UDK can't find the parent struct {parent} from here")
        for value in re.findall(r"(?m)^const \w+ = (-?\d+[qiulQIUL]+);", f.read_text("latin-1")): problems.append(f"{name}: UDK doesn't know the number {value}")
    problems += parts(generated, sources, chain, types)
    done = set()
    def visit(n, path):
        if n in path: problems.append("in a circle: " + " > ".join(path[path.index(n):] + [n])); return
        if n in done or n not in new: return
        c = new[n][1]
        for d in ({c["base"]} | c["options"].get("dependson", set())): visit(d, path + [n])
        done.add(n)
    for n in new: visit(n, [])
    print("\n".join(problems[:60])); print(f"{len(new)} classes, {len(problems)} problems"); return bool(problems)


def parts(generated, sources, chain, types):
    """Default subobjects: those that are changed or used have to exist, and so does their class."""
    out, made, text = [], {}, {}
    for root in (sources, generated):
        for f in Path(root).rglob("*.uc"):
            t = text[f.stem.lower()] = strip(f.read_text("latin-1")); made[f.stem.lower()] = {n.lower() for n in re.findall(r"(?i)begin\s+object\s+class\s*=\s*\w+\s+name\s*=\s*(\w+)", t)}
    for f in Path(generated).rglob("*.uc"):
        name = f.stem.lower(); have = set().union(*(made.get(k, set()) for k in chain(name)))
        for cls in re.findall(r"Begin Object Class=(\w+)", text[name]):
            if cls.lower() not in types: out.append(f"{name}: a subobject of {cls}, which doesn't exist")
        for n in re.findall(r"Begin Object Name=(\w+)", text[name]) + re.findall(r"(?m)^\s*Components\.Add\((\w+)\)", text[name]):
            if n.lower() not in have: out.append(f"{name}: there's no subobject {n}")
        for n in re.findall(r"(?m)class'(\w+)'", text[name]):
            if n.lower() not in types: out.append(f"{name}: class'{n}' doesn't exist")
    return out


if __name__ == "__main__": sys.exit(main(*sys.argv[1:]))
