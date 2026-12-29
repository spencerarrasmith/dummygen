"""Reads the declarations of an UnrealScript file, to compare two of them. Shares no code with the generator."""
import re

MODIFIERS = set("""private protected public privatewrite protectedwrite repnotify interp nontransactional editoronly notforconsole repretry
archetype edithide edittextbox crosslevelpassive crosslevelactive init native const editfixedsize editconst noexport export noimport noclear
editinline editinlineuse duplicatetransient databinding serializetext deprecated globalconfig config localized transient input instanced
edfindable travel optional out coerce skip final static simulated singular iterator latent exec event function delegate reliable unreliable
server client operator preoperator postoperator atomic immutable strictconfig immutablewhencooked atomicwhencooked auto allowabstract
crosslevel virtual noexportheader k2call k2override k2pure const""".split())
TOKEN = re.compile(r'"(?:\\.|[^"\\\n])*"|\'[^\'\n]*\'|[A-Za-z_]\w*|[-+]?(?:0x[0-9a-fA-F]+|\d+\.?\d*(?:[eE][-+]?\d+)?f?|\.\d+f?)|\S')


def strip(text):
    """Without comments and with the compiler's `if blocks resolved the way UDK was built: only ShippingPC is defined."""
    out, i, n = [], 0, len(text)
    for m in re.finditer(r'"(?:\\.|[^"\\\n])*"|/\*|//[^\n]*', text):
        if m.start() < i: continue
        out.append(text[i:m.start()])
        if m[0] == "/*":                # these nest
            depth, i = 1, m.end()
            while depth and (e := re.compile(r"/\*|\*/").search(text, i)): depth += 1 if e[0] == "/*" else -1; i = e.end()
            out.append(" ")
        else: out.append(m[0] if m[0][0] == '"' else ""); i = m.end()
    text = re.sub(r"`\{\w+\}", "", "".join(out) + text[i:])       # macros inside of a declaration
    while m := re.search(r"`if\s*\(([^()]*(?:\([^()]*\))?[^()]*)\)((?:(?!`if\b).)*?)(?:`else((?:(?!`if\b).)*?))?`endif", text, re.S):
        negative = re.match(r"\s*`(is)?notdefined", m[1], re.I) and "shipping" not in m[1].lower() or re.match(r"\s*`(is)?defined", m[1], re.I) and "shipping" in m[1].lower()
        text = text[:m.start()] + (m[2] if negative else m[3] or "") + text[m.end():]
    return text


class Parser:
    def __init__(self, text): self.t = TOKEN.findall(strip(text)); self.i = 0; self.includes = "`include" in text

    def peek(self, k=0): return self.t[self.i + k].lower() if self.i + k < len(self.t) else ""
    def take(self): self.i += 1; return self.t[self.i - 1]
    def until(self, end):
        out = []
        while self.i < len(self.t) and self.t[self.i] != end: out.append(self.take())
        self.i += 1; return out

    def block(self):
        """The tokens inside of {...}, whose { is next"""
        assert self.take() == "{"; depth, start = 1, self.i
        while depth:
            x = self.take(); depth += (x == "{") - (x == "}")
        return self.t[start:self.i - 1]

    def modifiers(self, skip=()):
        out = set(); numbered = ("native", "operator", "preoperator", "postoperator")
        while self.peek() in MODIFIERS and self.peek() not in skip and self.peek(1) not in (";", ",", ")", "["):
            if self.peek(1) == "(" and self.peek() not in numbered: break       # a function with such a name
            w = self.take().lower(); out.add(w)
            if self.peek() == "{" and w in MODIFIERS: self.block()      # private{C++}
            if self.peek() == "(" and w in numbered: out.add(w + "".join(self.until(")") + [")"]))
        return frozenset(out)

    def type(self):
        out = self.take().lower()
        if out in ("enum", "struct"): raise SyntaxError(out)
        while self.peek() == ".": self.take(); out = self.take().lower()
        if self.peek() == "{": self.block()
        if self.peek() == "<":
            self.take(); depth, inner = 1, []
            while depth:
                x = self.take(); depth += (x == "<") - (x == ">")
                if x == ">" and not depth: break
                inner.append(x.lower())
            if out == "array": inner = [x for x in inner if x not in MODIFIERS]
            out += "<" + "".join(inner) + ">"
        return re.sub(r"(<|^)(?:\w+\.)+(?=\w)", r"\1", out)

    def variables(self, owner, result, enums, structs):
        """After `var` or `struct`'s contents: var(Category) modifiers type A, B[2]<meta>;"""
        group = None
        if self.peek() == "(": self.take(); group = "".join(self.until(")")).strip('"').lower() or owner
        mods = self.modifiers(skip=("function", "delegate"))
        if self.peek() == "enum": self.take(); kind = self.enum(enums)
        elif self.peek() == "struct": self.take(); kind = self.struct(owner, enums, structs)
        else: kind = self.type()
        while self.peek() == "{": self.block()
        while True:
            name = self.take(); size = ""
            if self.peek() == "{": self.block()
            if self.peek() == "[": self.take(); size = "".join(self.until("]")).lower().split(".")[-1]
            if self.peek() == "{": self.block()
            if self.peek() == "<": self.until(">")
            if not name.lower().startswith(("__", "vftable_")): result[name.lower()] = (kind, size, mods, group)
            if self.take() == ";": break

    def enum(self, enums):
        name = self.take(); body = " ".join(self.block()); body = re.sub(r"<[^>]*>", "", body)
        enums[name.lower()] = [v.strip().lower() for v in body.split(",") if v.strip()]; return name.lower()

    def struct(self, owner, enums, structs):
        mods = set(self.modifiers()); base = None
        if self.peek() == "{": self.block()             # its name in C++
        name = self.take()
        if self.peek() == "extends":
            self.take(); base = self.take().lower()
            while self.peek() == ".": self.take(); base = self.take().lower()
        inner = Parser(""); inner.t = self.block(); members, values = {}, None
        while inner.i < len(inner.t):
            w = inner.take().lower()
            if w == "var": inner.variables(name.lower(), members, enums, structs)
            elif w == "structcpptext": inner.block()
            elif w == "structdefaultproperties": values = inner.block()
            elif w == "enum": inner.enum(enums)
            elif w == "struct": inner.struct(owner, enums, structs)
        structs[name.lower()] = (frozenset(mods), base, members); return name.lower()

    def file(self):
        out = dict(name="", base="", options={}, consts={}, enums={}, structs={}, vars={}, functions={}, states={}, includes=self.includes)
        while self.i < len(self.t):
            w = self.peek()
            if w in ("class", "interface") and not out["name"]:
                self.take(); out["name"] = self.take().lower(); words = [x.lower() for x in self.until(";")]
                if words[:1] == ["extends"]: out["base"] = words[1]; words = words[2:]
                i = 0
                while i < len(words):
                    key, i = words[i], i + 1; values = set()
                    if key == "within": values = {words[i]}; i += 1
                    elif i < len(words) and words[i] == "(": j = words.index(")", i); values = {x for x in words[i + 1:j] if x != ","}; i = j + 1
                    out["options"].setdefault(key, set()).update(values)
            elif w == "const": self.take(); n = self.take(); self.take(); out["consts"][n.lower()] = "".join(self.until(";"))
            elif w == "enum": self.take(); self.enum(out["enums"])
            elif w == "struct": self.take(); self.struct(out["name"], out["enums"], out["structs"])
            elif w == "var": self.take(); self.variables(out["name"], out["vars"], out["enums"], out["structs"])
            elif w in ("cpptext", "replication"): self.take(); self.block()
            elif w == "defaultproperties": self.take(); self.block()
            elif w == "state" or w in ("auto", "simulated") and "state" in (self.peek(1), self.peek(2)): self.state(out)
            elif w in MODIFIERS: self.function(out["functions"])
            elif w == "`" or w == ";" or w == "#": self.take()
            else: self.take()
        return out

    def function(self, functions):
        mods = self.modifiers(); header = []
        while self.peek() != "(" or not header: header.append(self.take())
        inner = Parser(""); inner.t = header; name = header[-1].lower(); inner.t = header[:-1]; result = ""
        if inner.t and any(m.startswith(("operator", "preoperator", "postoperator")) for m in mods):
            result = header[0].lower(); name = "".join(header[1:]).lower()
        elif inner.t: inner.modifiers(); result = inner.type()
        self.take(); parameters = []
        while self.peek() != ")":
            m = self.modifiers(); kind = self.type(); n = self.take().lower(); size = ""
            if self.peek() == "[": self.take(); size = "".join(self.until("]")).lower()
            if self.peek() == "=":
                depth = 0
                while depth or self.peek() not in (",", ")"): x = self.take(); depth += (x == "(") - (x == ")")
            if self.peek() == ",": self.take()
            parameters.append((kind, n, size, m))
        self.take()
        if self.peek() == "const": self.take(); mods |= {"const"}
        if self.peek() == "{": self.block()
        functions[name + ("" if not any("operator" in m for m in mods) else str([p[0] for p in parameters]))] = (mods, result, parameters)

    def state(self, out):
        mods = self.modifiers(); self.take()
        if self.peek() == "(": self.until(")"); mods |= {"()"}
        name = self.take().lower(); base = None
        if self.peek() == "extends": self.take(); base = self.take().lower()
        inner = Parser(""); inner.t = self.block(); functions = {}
        while inner.i < len(inner.t):
            w = inner.peek()
            if w == "ignores": inner.until(";")
            elif w in MODIFIERS:
                start = inner.i
                try: inner.function(functions)
                except IndexError: inner.i = start + 1
            else: break                 # its code
        out["states"][name] = (mods, base, functions)


def read(text): return Parser(text).file()
