"""Rewrites UDK's packages the way Rocket League stores them (licensee version 34), and checks that the same comes out.

    python tests/as_rocket_league.py <folder with .u files>

This runs the code for the game's layout without any file of the game. It can't show whether the layout is right.
"""
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[2]))          # the folder that dummygen is in
from dummygen.describe import describe
from dummygen.package import Package, Reader
from dummygen.uc import Writer
from dummygen.world import World

PACKAGES = {"core", "engine", "gfxui", "akaudio", "projectx", "tagame"}        # others in the folder are ignored


def additions(o):
    """[(position, bytes)] of what the game has in addition, found by walking over the original."""
    r = o.reader(); at = []; kind = o.class_name; name = struct.pack("<ii", 0, 0)
    text = lambda s: struct.pack("<i", len(s) + 1) + s.encode("latin-1") + b"\0"
    if kind.endswith("Property") and o.cls.outer and o.cls.outer.name == "Core":
        r.skip(4 + 8 + 4 + 4); flags = r.u64(); r.skip(12 + 2 * bool(flags & 0x20)); at.append((r.pos, text(o.name)))
        if kind in ("ObjectProperty", "ComponentProperty", "InterfaceProperty", "ClassProperty"): r.skip(4); at.append((r.pos, name))
        if kind == "BoolProperty": at.append((r.pos, bytes(4)))
    elif kind in ("Function", "Class"):
        r.skip(4 + 8 * (kind == "Function") + 4 * 5 + 4 * 3); r.skip(r.i32())
        if kind == "Function": r.skip(2 + 1 + 4); at.append((r.pos, bytes(4)))
        else:
            r.skip(4 + 2 + 4); r.skip(12 * r.i32()); r.skip(4); at.append((r.pos, bytes(4))); r.skip(4 + 8)
            r.skip(12 * r.i32()); r.skip(8 * r.i32())
            for _ in range(4): r.skip(8 * r.i32())
            r.skip(4); r.skip(8 * r.i32()); r.text()
            at += [(r.pos, text("extra") + bytes(4) + struct.pack("<i", 1) + name), (r.end, struct.pack("<i", 1) + name + bytes(4))]
    return at


def convert(package):
    data, bodies = package.data, []
    for o in package.exports:
        body, last = b"", o.body[0]
        for pos, extra in additions(o): body += data[last:pos] + extra; last = pos
        bodies.append(body + data[last:sum(o.body)])
    r = Reader(package, 0, len(data)); r.skip(12); r.text(); r.skip(4); counts = r.pos
    export_at = struct.unpack_from("<i", data, counts + 12)[0]; r.pos = export_at; entries = []
    for _ in package.exports:
        start = r.pos; r.skip(36); offset_at = r.pos; r.skip(8); r.skip(4 * r.i32() + 20); entries.append((data[start:offset_at], data[offset_at + 4:r.pos]))
    start = len(data) + sum(len(a) + len(b) + 8 for a, b in entries); table = b""     # appended, so nothing else has to move
    for (a, b), body in zip(entries, bodies): table += a[:32] + struct.pack("<iq", len(body), start) + b; start += len(body)
    out = bytearray(data + table + b"".join(bodies)); struct.pack_into("<H", out, 6, 34); struct.pack_into("<i", out, counts + 12, len(data))
    return Package(bytes(out), package.title)


def main(folder):
    original = World.load(sorted(f for f in Path(folder).glob("*.u") if f.stem.lower() in PACKAGES)); game = World([convert(p) for p in original.packages.values()])
    a, b = (describe(w, Writer(w)) for w in (original, game)); a.pop("packages"); b.pop("packages")
    print("same" if a == b and not game.errors else f"different: {list(game.errors.items())[:5]}", f"({len(a['classes'])} classes)"); return a != b


if __name__ == "__main__": sys.exit(main(*sys.argv[1:]))
