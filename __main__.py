"""Command line. See the README."""
import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

from . import __version__
from .describe import changes, describe
from .filter import Filter
from .package import Package, PackageError
from .script import PROPERTIES, decode, is_field
from .target import Target
from .uc import Writer
from .world import World

# Everything with script in it, when a folder is given
SCRIPTS = {"core", "engine", "gameframework", "gfxui", "ipdrv", "windrv", "onlinesubsystemeos", "onlinesubsystemsteamworks", "akaudio", "projectx", "tagame"}


DUMMIES = {"akaudio", "projectx", "tagame"}             # the packages that dummies are for


def packages(paths, udk=False):
    found = []
    for path in map(Path, paths):
        if not path.is_dir(): found.append(Package.load(path)); continue
        if udk: files = [f for f in sorted(path.glob("*.u")) if f.stem.lower() not in DUMMIES]
        else: files = [f for f in sorted(path.iterdir()) if f.suffix.lower() in (".u", ".upk") and f.stem.lower().removesuffix("_decrypted") in SCRIPTS]
        chosen = {}
        for f in sorted(files, key=lambda f: f.stem.lower().endswith("_decrypted")): chosen[f.stem.lower().removesuffix("_decrypted")] = f
        if not chosen: raise PackageError(f"no script packages in {path}")
        found += [Package.load(f) for f in chosen.values()]
    return World(found)


def generate(args):
    game, udk = packages(args.game), packages(args.udk, udk=True); game.fallback = udk
    chosen = Filter(args.filter) if args.filter else None; target = Target(game, udk, chosen.drop if chosen else ())
    comments, older = {}, [packages([p]) for p in args.comments]
    for world in older + [game]: comments.update(world.comments())
    writer = Writer(game, target, comments, older); out = Path(args.out)
    wrote = []
    def write(package, name, text):
        wrote.append((package, name))
        folder = out / package / "Classes"; folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{name}.uc").write_text(text, "latin-1", "replace", newline="\r\n")
    failed = []
    for c in target.written.values():
        try: write(c.object.package.title, c.name, writer.cls(c))
        except PackageError as e: failed.append(f"{c.object.path}: {e}")
    moved = {}
    for f in target.moved.values(): moved.setdefault(f.object.package.title, []).append(f)
    for package, found in moved.items(): write(package, target.types_name(package), writer.types(package, found))

    now = {(p, f"{n}.uc") for p, n in wrote}; old = [f for f in out.glob("*/Classes/*.uc") if (f.parts[-3], f.name) not in now]
    same = [f"{c.object.path}" for c in target.written.values() if c.object.path.lower() in udk.paths]
    print(f"dummygen {__version__}: {len(target.written) - len(failed)} classes in {out}")
    for p in sorted({c.object.package.title for c in target.written.values()}): print(f"  {p}: {sum(c.object.package.title == p for c in target.written.values())}")
    if chosen: print(*chosen.report(target, writer), sep="\n")
    if target.moved: print(f"  {len(target.moved)} enums and structs in " + ", ".join(target.types_name(p) for p in moved))
    absent = {i.path.split(".")[0] for p in game.packages.values() for i in p.imports if i.class_name == "Class" and i.path.split(".")[0].lower() not in game.packages}
    if absent: print("packages that others refer to, but weren't given:", ", ".join(sorted(absent)))
    problems = failed + [f"{n}: {e}" for n, e in {**game.errors, **target.unreadable}.items()]
    if problems: print(f"couldn't be read or written ({len(problems)}):", *problems[:20], sep="\n  ")
    if orphans := target.orphans(): print(f"UDK can't compile these, their parent class is missing ({len(orphans)}):", *(f"{a} extends {b}" for a, b in orphans[:20]), sep="\n  ")
    for note in target.untangled: print("needed each other to compile:", note)
    for circle in target.circles(): print("still need each other to compile:", " > ".join(circle))
    if target.elsewhere: print("left out, UDK has a class with that name in another package:", ", ".join(target.elsewhere))
    if old: print(f"{len(old)} files are left over from an earlier run and should be deleted:", ", ".join("/".join(f.parts[-3:]) for f in old[:20]))
    if same: print("UDK already has these, they'd be replaced:", ", ".join(same))
    if writer.left_out:
        print("commented out, by reason:"); summary = {}
        for reason, n in writer.left_out.items(): key = "something is missing" if reason.endswith(" is missing") else "something is filtered out" if reason.endswith(" is filtered out") else reason; key = "overrides an existing function" if key.startswith("overrides") else key; summary[key] = summary.get(key, 0) + n
        for reason, n in sorted(summary.items(), key=lambda x: -x[1]): print(f"  {n:6,}  {reason}")
        missing = [(n, r) for r, n in writer.left_out.most_common() if r.endswith(" is missing")][:15]
        if missing: print("missing most often:", ", ".join(f"{r.removesuffix(' is missing')} ({n})" for n, r in missing))


def check(args):
    """Reads everything and says what doesn't work. Meant for new versions of the game."""
    world = packages(args.game); print(f"dummygen {__version__}")
    for p in world.packages.values():
        good, bad = Counter(), {}
        for o in p.exports:
            kind = "Property" if o.class_name in PROPERTIES else o.class_name if is_field(o) else "default values"
            try:
                if is_field(o): decode(o)
                elif world.in_default(o): world.read_defaults(o)
                else: continue
                good[kind] += 1
            except (PackageError, ValueError, RecursionError) as e: bad.setdefault((o.class_name, re.sub(r"0x[0-9A-F]+|\d+", "N", str(e))), []).append(f"{o.path} ({o.body[1]} bytes: {e})")
        print(f"{p.title}: version {p.version}/{p.licensee}, engine {p.engine}. Read: " + ", ".join(f"{n:,} {k}" for k, n in good.most_common()))
        for (kind, _), found in sorted(bad.items(), key=lambda x: -len(x[1])): print(f"  {len(found):,} x {kind}, such as {found[0]}")


def dump(args):
    game = packages(args.game); found = describe(game, Writer(game, comments={}))
    Path(args.out).write_text(json.dumps(found, separators=(",", ":")), "utf-8"); print(f"{len(found['classes'])} classes in {args.out}")
    if game.errors: print(f"couldn't be read ({len(game.errors)}):", *(f"{n}: {e}" for n, e in list(game.errors.items())[:20]), sep="\n  ")


def diff(args): print("\n".join(changes(*(json.loads(Path(p).read_text("utf-8")) for p in (args.old, args.new)))))


def main():
    parser = argparse.ArgumentParser(prog="dummygen", description="Writes dummy classes from compiled UnrealScript packages.")
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(required=True)
    c = commands.add_parser("generate", help="write .uc files for UDK"); c.set_defaults(run=generate)
    c.add_argument("game", nargs="+", help="decrypted packages of the game, or a folder with them")
    c.add_argument("--udk", nargs="+", required=True, help="Core.u, Engine.u and GFxUI.u of UDK, or a folder with only those")
    c.add_argument("--comments", nargs="*", default=[], metavar="FILE.u", help="uncooked packages to take comments from, such as older dummy classes")
    c.add_argument("--filter", metavar="FILE.csv", help="leave out the classes that have a mark in its column Extraneous")
    c.add_argument("-o", "--out", default="Src")
    c = commands.add_parser("check", help="try to read everything, and say what fails"); c.set_defaults(run=check); c.add_argument("game", nargs="+")
    c = commands.add_parser("json", help="write everything about the classes to one file"); c.set_defaults(run=dump)
    c.add_argument("game", nargs="+"); c.add_argument("-o", "--out", default="classes.json")
    c = commands.add_parser("diff", help="what changed between two JSON files, as Markdown"); c.set_defaults(run=diff)
    c.add_argument("old"); c.add_argument("new")
    args = parser.parse_args()
    try: args.run(args)
    except (PackageError, OSError) as e: sys.exit(f"error: {e}")


if __name__ == "__main__": main()
