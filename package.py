"""Reads the tables of Unreal Engine 3 packages (.u, .upk, .udk): names, imports and exports.

Works for UDK and for Rocket League packages that are already decrypted and decompressed. What Rocket League stores
differently depends on the package's licensee version, 0 in UDK. The numbers are from UELib (github.com/EliotVU/Unreal-Library).
"""
import struct
from dataclasses import dataclass, field
from pathlib import Path

TAG = 0x9E2A83C1
COOKED = 0x8                            # package flag
CLASS_DEFAULT = 0x200                   # object flags
HAS_STACK = 0x0200000000000000
NATIVE = 0x0400000000000000


class PackageError(Exception):
    pass


class Reader:
    """A little-endian cursor over part of a package."""

    def __init__(self, package, start, end):
        self.package, self.data, self.pos, self.end = package, package.data, start, end

    def unpack(self, fmt):
        size = struct.calcsize("<" + fmt)
        if self.pos + size > self.end: raise PackageError(f"reading past the end at 0x{self.pos:X}")
        got = struct.unpack_from("<" + fmt, self.data, self.pos); self.pos += size
        return got[0] if len(got) == 1 else got

    def u8(self): return self.unpack("B")
    def u16(self): return self.unpack("H")
    def i32(self): return self.unpack("i")
    def u32(self): return self.unpack("I")
    def u64(self): return self.unpack("Q")

    def skip(self, size):
        if size < 0 or self.pos + size > self.end: raise PackageError(f"skipping {size} bytes at 0x{self.pos:X}")
        self.pos += size

    def count(self, element=1):
        """The length of an array. Checked, so that a wrong layout fails here instead of in a huge loop."""
        n = self.i32()
        if n < 0 or n * element > self.end - self.pos: raise PackageError(f"impossible count {n} at 0x{self.pos - 4:X}")
        return n

    def text(self):
        n = self.i32(); size = n if n >= 0 else -2 * n; start = self.pos; self.skip(size)
        raw = self.data[start:self.pos]
        return raw[:-1].decode("latin-1") if n >= 0 else raw[:-2].decode("utf-16-le")

    def name(self): return self.package.name(*self.unpack("ii"))
    def obj(self): return self.package.object(self.i32())
    def names(self): return [self.name() for _ in range(self.count(8))]


@dataclass(eq=False)
class Object:
    """An import or an export. `body` is only set for exports."""
    package: "Package" = field(repr=False)
    index: int
    name: str
    class_name: str
    outer_index: int = field(repr=False)
    class_index: int = field(default=0, repr=False)     # of exports, 0 for a class
    flags: int = 0
    super_index: int = field(default=0, repr=False)
    archetype_index: int = field(default=0, repr=False)
    body: tuple = None                  # (offset, size)

    @property
    def outer(self): return self.package.object(self.outer_index)
    @property
    def cls(self): return self.package.object(self.class_index)
    @property
    def super(self): return self.package.object(self.super_index)
    @property
    def archetype(self): return self.package.object(self.archetype_index)
    @property
    def is_import(self): return self.index < 0

    @property
    def path(self):
        """With the package in front, for imports and exports alike: Engine.Actor.Location"""
        parts, o = [], self
        while o: parts.append(o.name); o = o.outer
        if not self.is_import: parts.append(self.package.title)
        return ".".join(reversed(parts))

    def reader(self): return Reader(self.package, self.body[0], sum(self.body))


class Package:
    def __init__(self, data, title):
        self.data, self.title = data, title
        r = Reader(self, 0, len(data))
        if len(data) < 64 or r.u32() != TAG: raise PackageError("not a little-endian Unreal package. Is it still encrypted?")
        self.version, self.licensee = r.unpack("HH")
        r.i32(); r.text(); self.flags = r.u32()
        names, name_at, exports, export_at, imports, import_at = r.unpack("6i")
        r.unpack("5i"); r.skip(16)                                      # depends, guid and thumbnail tables; the guid
        for _ in range(r.count(12)): r.unpack("3i")                     # generations
        self.engine, self.cooker, _, chunks = r.unpack("4i")
        if chunks: raise PackageError("compressed. Use a tool that decrypts and decompresses it first")
        # The rest of the header isn't needed, and differs in cooked packages.

        r.pos = name_at; self._names = []
        try:
            for _ in range(names): self._names.append(r.text()); r.skip(8)
        except (PackageError, UnicodeDecodeError): raise PackageError("the names can't be read. Is it still encrypted?") from None
        r.pos = import_at; self.imports = []
        for i in range(imports):
            _, kind, outer, name = r.name(), r.name(), r.i32(), r.name()
            self.imports.append(Object(self, -i - 1, name, kind, outer))
        r.pos = export_at; self.exports = []
        for i in range(exports):
            kind, parent, outer = r.unpack("3i"); name = r.name(); archetype = r.i32(); flags = r.u64()
            size, offset = r.unpack("iq" if self.licensee >= 22 else "ii")
            r.u32(); r.skip(4 * r.count(4)); r.skip(20)                 # export flags, net objects, guid, package flags
            if size < 0 or offset < 0 or offset + size > len(data): raise PackageError(f"export {name} lies outside of the file")
            self.exports.append(Object(self, i + 1, name, "", outer, kind, flags, parent, archetype, (offset, size)))
        for o in self.exports: o.class_name = o.cls.name if o.cls else "Class"

    @classmethod
    def load(cls, path):
        """The name of a package is that of its file. Tools for Rocket League add _decrypted to it."""
        path = Path(path); title = path.stem
        if title.lower().endswith("_decrypted"): title = title[:-len("_decrypted")]
        try: return cls(path.read_bytes(), title)
        except PackageError as e: raise PackageError(f"{path.name}: {e}") from None

    def name(self, index, number=0):
        if not 0 <= index < len(self._names) or number < 0: raise PackageError(f"name {index} doesn't exist")
        return f"{self._names[index]}_{number - 1}" if number else self._names[index]

    def object(self, index):
        table = self.exports if index > 0 else self.imports
        if abs(index) > len(table): raise PackageError(f"object {index} doesn't exist")
        return table[abs(index) - 1] if index else None
