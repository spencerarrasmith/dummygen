"""The list of classes that aren't wanted: a .csv file with the columns Extraneous and Class.

Any mark in Extraneous drops the class. Its other columns are for people, except for the reason, which the log shows.
"""
import csv
import textwrap
from pathlib import Path

from .package import PackageError

MARK, NAME, REASON = "Extraneous", "Class", "Possibly extraneous because"


class Filter:
    def __init__(self, path):
        data = Path(path).read_bytes()
        try: text = data.decode("utf-8-sig")
        except UnicodeDecodeError: text = data.decode("cp1252", "replace")           # Excel, unless it's told otherwise
        first = text.split("\n", 1)[0]; rows = csv.DictReader(text.splitlines(), delimiter=";" if first.count(";") > first.count(",") else ",")
        if lacks := [c for c in (MARK, NAME) if c not in (rows.fieldnames or ())]: raise PackageError(f"{path}: there's no column {' or '.join(lacks)}")
        self.path, self.listed, self.drop = path, {}, {}         # name in lower case: name, and for the dropped ones: reason
        for row in rows:
            if not (name := (row[NAME] or "").strip()): continue
            self.listed[name.lower()] = name
            if (row[MARK] or "").strip(): self.drop[name.lower()] = (row.get(REASON) or "").strip() or "No reason given"

    def report(self, target, writer):
        """Lines for the log: every class that's removed, by reason, and what that has done to the others."""
        groups = {}
        for c in target.filtered.values(): groups.setdefault(self.drop[c.name.lower()], []).append(c.name)
        out = [f"filter {self.path}: {len(target.filtered)} classes removed"]
        for reason, names in sorted(groups.items(), key=lambda x: (-len(x[1]), x[0])): out += [f"  {reason} ({len(names)}):", wrapped(names)]
        if target.parents: out += [f"marked, but kept, because classes that stay are based on them ({len(target.parents)}):", wrapped(target.parents)]
        if writer.lost:
            out.append(f"settings that are gone, because their type was removed ({sum(map(len, writer.lost.values()))}):")
            out += [textwrap.fill(f"{c}: " + ", ".join(f"{p} ({t})" for p, t in found), 150, initial_indent="  ", subsequent_indent="      ") for c, found in sorted(writer.lost.items())]
        have = {o.name.lower() for p in target.game.packages.values() for o in p.exports if o.class_name == "Class"}
        if new := [c.name for c in target.written.values() if c.name.lower() not in self.listed]: out += [f"kept, because the list doesn't have them ({len(new)}). New in the game?", wrapped(new)]
        if gone := [n for k, n in self.listed.items() if k not in have]: out += [f"in the list, but not in these packages ({len(gone)}):", wrapped(gone[:20]) + (", ..." if len(gone) > 20 else "")]
        return out


def wrapped(names): return textwrap.fill(", ".join(sorted(names, key=str.lower)), 150, initial_indent="    ", subsequent_indent="    ")
