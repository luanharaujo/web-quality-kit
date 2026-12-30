"""Rule A8 of the login check: "Sign in with Google" (method `google_oidc`).

Used by auth_check.py. Static only: it reads the source and starts nothing.

How the source is read. The two routes (`oauth_start`, `oauth_callback`) are
found by their registration, Hono's `app.get("/path", ...handlers)` included
(sub-apps mounted with `.route()` and `.basePath()` too), by a pathname
comparison, or by "handler": "file:function". The handler is then unrolled:
each call to a function of the repository is followed by the body of that
function, so "the state is compared before the code is exchanged" is a question
about positions in one text, even when the steps live in other files. A name is
followed to its value (constants, parameters, destructuring, imports).

It fails closed: what cannot be followed (a login library, a class, a function
kept in a variable) counts as missing, and the message says what was expected.
It reads code written in good faith; code that hides on purpose is for the
reviewer, and what the server really answers is for the server checks.
"""
import json
import os
import re
from bisect import bisect_right
from urllib.parse import urlsplit

METHOD = "google_oidc"
START, CALLBACK = "oauth_start", "oauth_callback"
KINDS = {START, CALLBACK}
# A sign in (not an integration with Google's APIs): the authorization address
# and the "openid" scope in the same file.
class Undeclared:
    address = re.compile(r"accounts\.google\.com/o/oauth2")
    scope = re.compile(r"""["'`+\s=]openid\b""")

    def finditer(self, text):
        found = list(self.address.finditer(text))
        if found and self.scope.search(text):
            yield from found

    def search(self, text):
        return next(self.finditer(text), None)


UNDECLARED = Undeclared()
# The only address override: the local Google of the tests.
OVERRIDE = "GOOGLE_OIDC_URL"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_ORIGIN = "https://oauth2.googleapis.com"
TOKEN_URL = TOKEN_ORIGIN + "/token"
ISSUERS = {"https://accounts.google.com", "accounts.google.com"}
SCOPES = {"openid", "email", "profile"}
MAX_SKEW = 60  # seconds

OPEN, SEP, CLOSE = "\ue000", "\ue001", "\ue002"  # an unrolled call: OPEN parameters SEP body CLOSE
MAX_DEPTH = 8
MAX_FLAT = 400_000

KEYWORDS = set("""if else for while do switch case break continue return function async await new typeof void delete in of
instanceof const let var try catch finally throw class extends import export default yield true false null undefined this
super as satisfies static public private readonly""".split())
BUILTINS = set("""URL URLSearchParams String Number Boolean Math Date JSON Object Array Set Map Promise Error
encodeURIComponent decodeURIComponent TextEncoder TextDecoder Uint8Array ArrayBuffer Request Response Headers
AbortSignal AbortController btoa atob crypto globalThis isNaN parseInt NaN Infinity string number boolean unknown any
never""".split())
GENERIC = r"(?:<[^()=;]{0,200}?>)?"
CALL = re.compile(r"(?:(?<![\w$.])([A-Za-z_$][\w$]*)\s*\.\s*)?(?<![\w$])([A-Za-z_$][\w$]*)\s*" + GENERIC + r"\(")
IDENT = re.compile(r"(?<![\w$.])(?:\.\.\.)?([A-Za-z_$][\w$]*)")
ENV = re.compile(r"(?<![\w$.])(?:[\w$]+\s*[?!]?\.\s*)*env\s*[?!]?\.\s*([A-Za-z_]\w*)")
ENV_OBJECT = re.compile(r"\s*\(*\s*(?:[\w$]+\s*[?!]?\.\s*)*env\s*\)*\s*")


# --- reading one file --------------------------------------------------------------

def mask(text):
    """The text with the inside of strings and patterns blanked, same length:
    brackets and names left in it are code. The ${} of a template stay."""
    out = list(text)
    n = len(text)

    def blank(a, b):
        for k in range(a, min(b, n)):
            if out[k] != "\n":
                out[k] = " "

    def scan(i, inner):
        """From i to the end, or to the "}" that closes a ${ when inner."""
        depth = 0
        while i < n:
            c = text[i]
            if c in "\"'":
                j = i + 1
                while j < n and text[j] != c and text[j] != "\n":
                    j += 2 if text[j] == "\\" else 1
                blank(i + 1, j)
                i = j + 1
            elif c == "`":
                j = i + 1
                while j < n and text[j] != "`":
                    if text.startswith("${", j):
                        out[j] = " "
                        end = scan(j + 2, True)
                        j = end + 1
                        continue
                    step = 2 if text[j] == "\\" else 1
                    blank(j, j + step)
                    j += step
                i = j + 1
            elif c == "/" and re.search(r"(?:^|[(,=:\[!&|?{};+*%~^>-]|\breturn)\s*$", text[max(0, i - 40):i]) \
                    and not text.startswith("//", i):
                j, cls = i + 1, False
                while j < n and text[j] != "\n" and (cls or text[j] != "/"):
                    if text[j] == "\\":
                        j += 1
                    elif text[j] in "[]":
                        cls = text[j] == "["
                    j += 1
                blank(i + 1, j)
                i = j + 1
            else:
                if inner:
                    if c == "{":
                        depth += 1
                    elif c == "}":
                        if not depth:
                            return i
                        depth -= 1
                i += 1
        return n

    scan(0, False)
    return "".join(out)


PAIRS = {"(": ")", "[": "]", "{": "}", OPEN: CLOSE}
CLOSERS = {v: k for k, v in PAIRS.items()}


def match(m, i, limit=None):
    """Index of the bracket that closes the one at i."""
    end = len(m) if limit is None else limit
    depth = 0
    for j in range(i, end):
        if m[j] in PAIRS:
            depth += 1
        elif m[j] in CLOSERS:
            depth -= 1
            if depth <= 0:
                return j
    return end - 1


def match_back(m, i):
    """Index of the bracket that opens the one closed at i."""
    depth = 0
    for j in range(i, -1, -1):
        if m[j] in CLOSERS:
            depth += 1
        elif m[j] in PAIRS:
            depth -= 1
            if depth <= 0:
                return j
    return 0


ADJACENT_GENERIC = re.compile(r"<[\w\s,.|&\[\]{}:?<>]*?>(?=\s*\()")
GOES_ON = re.compile(r"(?:[=(,\[{&|?:+*/<>!.-]|\b(?:return|await|new|typeof))\s*$")


def expr_end(m, i, limit=None):
    """Where the expression that starts at i ends (";", "," or a line that is over)."""
    end = len(m) if limit is None else limit
    j = i
    while j < end:
        c = m[j]
        if c in PAIRS:
            j = match(m, j, end) + 1
            continue
        if c in CLOSERS or c in ";," or c == SEP:
            return j
        if c == "<" and j and re.match(r"[\w$]", m[j - 1]):
            g = ADJACENT_GENERIC.match(m, j, end)
            if g:
                j = g.end()
                continue
        if c == "\n" and m[i:j].strip():
            after = re.compile(r"\s*").match(m, j, end).end()
            if not GOES_ON.search(m[max(i, j - 20):j]) and not (after < end and m[after] in ".?:&|+*/=,)-" + OPEN):
                return j
        j += 1
    return end


def split_args(m, a, b):
    """[(start, end)] of the arguments between a and b."""
    out, i = [], a
    while i < b:
        e = expr_end(m, i, b)
        while e < b and m[e] != ",":  # a line break or a stray closer inside an argument
            e = expr_end(m, e + 1, b)
        if m[i:e].strip():
            out.append((i, e))
        i = e + 1
    return out


class Def:
    def __init__(self, name, file, start, end, fn, params, body, expr=None, top=False):
        self.name, self.file, self.start, self.end = name, file, start, end
        self.fn, self.params, self.body, self.expr, self.top = fn, params, body, expr, top
        self.arrow = False


ARROW = re.compile(r"\s*(?:async\s+|async(?=\())?(?:<[^()]*>\s*)?(?:\(|([A-Za-z_$][\w$]*)\s*=>)")
FUNCTION = re.compile(r"\s*(?:async\s+)?function\b\s*\*?\s*(?:[A-Za-z_$][\w$]*)?\s*(?:<[^()]*>\s*)?\(")


def body_brace(m, i, end):
    """The "{" of a function body after its parameters, past a return type."""
    angle = 0
    j = i
    prev = ")"
    while j < end:
        c = m[j]
        if c == "{":
            if angle <= 0 and prev not in ":|&":
                return j
            j = match(m, j, end)
        elif c == "<":
            angle += 1
        elif c == ">" and m[j - 1] != "=":
            angle -= 1
        elif c == ";" and angle <= 0:
            return -1
        if not m[j].isspace():
            prev = m[j]
        j += 1
    return -1


def as_function(m, a, b):
    """(params range, body range, is expression) if m[a:b] is a function."""
    f = FUNCTION.match(m, a, b)
    if f:
        p = f.end() - 1
        q = match(m, p, b)
        k = body_brace(m, q + 1, b)
        return ((p + 1, q), (k + 1, match(m, k, b)), False) if k >= 0 else None
    f = ARROW.match(m, a, b)
    if not f:
        return None
    if f.group(1):
        params, i = (f.start(1), f.end(1)), f.end()
    else:
        p = f.end() - 1
        q = match(m, p, b)
        params = (p + 1, q)
        arrow = re.compile(r"\s*(?::[^;]*?)?=>").match(m, q + 1, b)
        if not arrow:
            return None
        i = arrow.end()
    brace = re.compile(r"\s*\{").match(m, i, b)
    if brace:
        k = brace.end() - 1
        return params, (k + 1, match(m, k, b)), False
    return params, (i, b), True


ASSIGN_AT = re.compile(r"=(?![=>])")


def value_start(m, i, end):
    """After "const name", past a type annotation, to the value ("=" at depth 0)."""
    angle = 0
    while i < end:
        c = m[i]
        if c in PAIRS:
            i = match(m, i, end) + 1
            continue
        if c == "<":
            angle += 1
        elif c == ">" and m[i - 1] != "=":
            angle -= 1
        elif c == "=" and angle <= 0 and ASSIGN_AT.match(m, i):
            return i + 1
        elif c in ";)" or (c == "," and angle <= 0) or c in CLOSERS:
            return -1
        i += 1
    return -1


class Source:
    """The files of the repository, read once, with their functions and imports."""

    def __init__(self, root, srcs, code):
        self.root, self.code = root, code
        self.files = [os.path.relpath(p, root) for p in srcs
                      if os.path.splitext(p)[1] in (".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".mts", ".cts")]
        self._text, self._mask, self._defs, self._imports = {}, {}, {}, {}

    def text(self, f):
        if f not in self._text:
            self._text[f] = self.code(os.path.join(self.root, f))
        return self._text[f]

    def mask(self, f):
        if f not in self._mask:
            self._mask[f] = mask(self.text(f))
        return self._mask[f]

    def defs(self, f):
        if f in self._defs:
            return self._defs[f]
        m, out = self.mask(f), []

        def function(name, start, a, b, end):
            fn = as_function(m, a, b)
            if fn:
                d = Def(name, f, start, end, True, fn[0], fn[1])
                d.arrow = fn[2]
                return d
            return None

        for x in re.finditer(r"\b(?:async\s+)?function\b\s*\*?\s*([A-Za-z_$][\w$]*)", m):
            fn = as_function(m, x.start(), len(m))
            if fn:
                out.append(Def(x.group(1), f, x.start(), fn[1][1] + 1, True, fn[0], fn[1]))
        for x in re.finditer(r"\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)", m):
            a = value_start(m, x.end(), len(m))
            if a < 0:
                continue
            b = expr_end(m, a)
            d = function(x.group(1), x.start(), a, b, b)
            if not d:
                # A function wrapped by a helper (Hono's createMiddleware, createHandlers).
                wrapped = re.match(r"\s*[\w$.]+\s*" + GENERIC + r"\(", m[a:b]) and re.search(r"=>|\bfunction\b", m[a:b]) \
                    and not re.match(r"\s*new\b", m[a:b]) and not re.match(r"\s*await\b", m[a:b])
                d = Def(x.group(1), f, x.start(), b, bool(wrapped), None, (a, b), (a, b))
            out.append(d)
        for x in re.finditer(r"\bexport\s+default\s+", m):
            b = expr_end(m, x.end())
            d = function("default", x.start(), x.end(), max(b, x.end()), b) or function("default", x.start(), x.end(), len(m), b)
            name = re.match(r"([A-Za-z_$][\w$]*)\s*(?:;|$|\n)", m[x.end():])
            if d:
                out.append(d)
            elif name:
                out.append(Def("default", f, x.start(), b, False, None, (x.end(), b), (x.end(), b)))
        fns = [d for d in out if d.fn]
        for d in out:
            around = [e for e in fns if e is not d and e.body[0] <= d.start and d.end <= e.body[1] + 1]
            d.scope = min(((e.body[0], e.body[1]) for e in around), key=lambda s: s[1] - s[0], default=(0, len(m)))
            d.top = not around
        self._defs[f] = out
        return out

    def imports(self, f):
        """{local name: (file, exported name)}; "*" for a namespace; and the list of specifiers."""
        if f in self._imports:
            return self._imports[f]
        t, names, specs = self.text(f), {}, []
        for x in re.finditer(r"""\bimport\s+(type\s+)?([^"';()]*?)\s*from\s*["']([^"']+)["']""", t):
            if x.group(1):
                continue
            target = self.find(f, x.group(3))
            specs.append((x.group(3), target))
            clause = x.group(2)
            ns = re.search(r"\*\s*as\s+([\w$]+)", clause)
            if ns:
                names[ns.group(1)] = (target, "*")
            for part in re.findall(r"\{([^}]*)\}", clause):
                for item in part.split(","):
                    y = re.fullmatch(r"\s*(?:type\s+)?([\w$]+)(?:\s+as\s+([\w$]+))?\s*", item)
                    if y:
                        names[y.group(2) or y.group(1)] = (target, y.group(1))
            y = re.match(r"\s*([\w$]+)\s*(?:,|$)", re.sub(r"\{[^}]*\}", "", clause))
            if y:
                names[y.group(1)] = (target, "default")
        for x in re.finditer(r"""\bexport\s+(?:type\s+)?(\*|\{[^}]*\})\s*(?:as\s+[\w$]+\s*)?from\s*["']([^"']+)["']""", t):
            target = self.find(f, x.group(2))
            specs.append((x.group(2), target))
            if x.group(1) == "*":
                names.setdefault("export *", []).append(target)
            else:
                for item in x.group(1)[1:-1].split(","):
                    y = re.fullmatch(r"\s*([\w$]+)(?:\s+as\s+([\w$]+))?\s*", item)
                    if y:
                        names["export " + (y.group(2) or y.group(1))] = (target, y.group(1))
        for x in re.finditer(r"""(?:\bimport\s*\(\s*|\brequire\s*\(\s*|\bimport\s+)["']([^"']+)["']""", t):
            specs.append((x.group(1), self.find(f, x.group(1))))
        self._imports[f] = (names, specs)
        return self._imports[f]

    def find(self, f, spec):
        """The file an import points to, or None (a package)."""
        if spec.startswith("."):
            base = os.path.normpath(os.path.join(os.path.dirname(f), spec))
        elif re.match(r"(?:@|~|#)?/|#", spec):  # a path alias of the bundler
            tail = re.sub(r"^(?:@|~|#)?/?", "", spec)
            stem = re.sub(r"\.(?:[cm]?[jt]sx?)$", "", tail)
            hits = [x for x in self.files if re.search(r"(?:^|/)" + re.escape(stem) + r"(?:/index)?\.[cm]?[jt]sx?$", x)]
            return hits[0] if len(hits) == 1 else None
        else:
            return None
        stem = re.sub(r"\.[cm]?jsx?$", "", base)
        exts = (".ts", ".tsx", ".mts", ".cts", ".js", ".mjs", ".cjs", ".jsx")
        for c in [base] + [stem + e for e in exts] + [os.path.join(base, "index" + e) for e in exts]:
            if os.path.isfile(os.path.join(self.root, c)):
                return c
        return None

    def exported(self, f, name, hops=0):
        """The definition of a name another file exports."""
        if not f or hops > 5:
            return None
        for d in self.defs(f):
            if d.name == name and d.top:
                if name == "default" and not d.fn:
                    inner = re.fullmatch(r"\s*([\w$]+)\s*", self.mask(f)[d.expr[0]:d.expr[1]])
                    return self.lookup(f, inner.group(1), d.start, hops + 1) if inner else d
                return d
        names, _ = self.imports(f)
        # `export { a as b }`, with or without `from`.
        if "export " + name in names:
            return self.exported(names["export " + name][0], names["export " + name][1], hops + 1)
        for x in re.finditer(r"\bexport\s*\{([^}]*)\}(?!\s*from)", self.mask(f)):
            for item in x.group(1).split(","):
                y = re.fullmatch(r"\s*([\w$]+)\s+as\s+([\w$]+)\s*", item)
                if y and y.group(2) == name:
                    return self.lookup(f, y.group(1), 0, hops + 1)
        for target in names.get("export *", []):
            d = self.exported(target, name, hops + 1)
            if d:
                return d
        return None

    def lookup(self, f, name, at, hops=0):
        """The definition a name has at a position of a file."""
        near = [d for d in self.defs(f) if d.name == name and d.scope[0] <= at <= d.scope[1]]
        if near:
            size = min(d.scope[1] - d.scope[0] for d in near)
            near = [d for d in near if d.scope[1] - d.scope[0] == size]
            before = [d for d in near if d.start <= at]
            return (before or near)[-1]
        names, _ = self.imports(f)
        if name in names and names[name][1] != "*":
            return self.exported(names[name][0], names[name][1], hops + 1)
        return None

    def member(self, f, space, name):
        """`space.name` where space is `import * as space`."""
        names, _ = self.imports(f)
        if space in names and names[space][1] == "*":
            return self.exported(names[space][0], name)
        return None


# --- the unrolled handler ------------------------------------------------------------

SETS = re.compile(r"\b(?:const|let|var)\s+(?:([A-Za-z_$][\w$]*)|\{)|(?<=[;{}\n" + SEP + r"])\s*([A-Za-z_$][\w$]*)\s*=(?![=>])")


class Scope:
    """One unrolled call, or a file-level value; `at` is where its text is in the file."""

    def __init__(self, parent, file, local, at):
        self.parent, self.file, self.local, self.at = parent, file, local, at
        self.open = self.sep = 0
        self.close = None


class Flat:
    """A handler with the bodies of the functions it calls in place."""

    def __init__(self, src, file, start, end):
        self.src = src
        self.t, self.m, self.size = [], [], 0
        self.marks = []  # (position, file, offset)
        self.scopes, self.at_open, self.opens, self.outer = [], {}, [], {}
        self.values = {}
        self.names, self.indexed = {}, 0
        self.root = self.current = self._scope(None, file, False, start)
        self._range(file, start, end, 0, ())
        self.root.close = self.main = self.size
        self._join()

    def _join(self):
        self.text, self.mask = "".join(self.t), "".join(self.m)
        self.t, self.m = [self.text], [self.mask]
        # Which scope is inside which, and where each name gets a value.
        around = []
        for s in self.scopes[len(self.opens):]:
            while around and around[-1].close < s.open:
                around.pop()
            self.outer[s] = around[-1] if around else self.root
            self.opens.append(s.open)
            self.at_open[s.open] = s
            around.append(s)
        for x in SETS.finditer(self.mask, self.indexed):
            if x.group(1):
                self.names.setdefault(x.group(1), []).append((x.start(1), x.end(1), "declared"))
            elif x.group(2):
                self.names.setdefault(x.group(2), []).append((x.start(2), x.end(), "assigned"))
            else:
                k = match(self.mask, x.end() - 1)
                for name in set(re.findall(r"[A-Za-z_$][\w$]*", self.mask[x.end():k])):
                    self.names.setdefault(name, []).append((x.start(), x.end(), "pattern"))
        self.indexed = len(self.mask)

    def _scope(self, parent, file, local, at):
        s = Scope(parent, file, local, at)
        s.open = s.sep = self.size
        self.scopes.append(s)
        return s

    def _emit(self, text, masked, file=None, off=None):
        if not text:
            return
        if file is not None:
            self.marks.append((self.size, file, off))
        self.t.append(text)
        self.m.append(masked)
        self.size += len(text)

    def _copy(self, f, a, b):
        if a < b:
            self._emit(self.src.text(f)[a:b], self.src.mask(f)[a:b], f, a)

    def where(self, pos):
        i = bisect_right([x[0] for x in self.marks], pos) - 1
        if i < 0:
            return "?"
        at, f, off = self.marks[i]
        off = min(off + pos - at, len(self.src.text(f)))
        return f"{f}:{self.src.text(f).count(chr(10), 0, off) + 1}"

    def _function(self, f, name, space, at):
        d = self.src.member(f, space, name) if space else self.src.lookup(f, name, at)
        # `const callback = handler`: another name for a function.
        for _ in range(3):
            if d and not d.fn and d.expr:
                alias = re.fullmatch(r"\s*([\w$]+)\s*", self.src.mask(d.file)[d.expr[0]:d.expr[1]])
                d = self.src.lookup(d.file, alias.group(1), d.start) if alias else None
        return d if d and d.fn else None

    def _range(self, f, a, b, depth, stack):
        m = self.src.mask(f)
        # Functions defined here are read where they are called.
        inner = [d for d in self.src.defs(f) if d.fn and a < d.start and d.end <= b and (f, d.start) not in stack]
        skip = {}
        for d in inner:
            if not any(e is not d and e.start <= d.start and d.end <= e.end for e in inner):
                skip[d.start] = d.end
        cursor = a
        starts = sorted(skip)
        i = a
        while i < b:
            c = CALL.search(m, i, b)
            nxt = next((s for s in starts if s >= i), None)
            if nxt is not None and (not c or nxt <= c.start()):
                self._copy(f, cursor, nxt)
                cursor = i = skip[nxt]
                continue
            if not c:
                break
            space, name = c.group(1), c.group(2)
            if (space is None and name in KEYWORDS) or re.search(r"\bfunction\s*\*?\s*$", m[max(a, c.start() - 20):c.start()]):
                i = c.end()
                continue
            p = c.end() - 1
            q = match(m, p, b)
            args = split_args(m, p + 1, q)
            listed = []  # `get("/x", [limit, handler])`: each item is an argument too
            for x, y in args:
                a = re.compile(r"\s*").match(m, x, y).end()
                listed += split_args(m, a + 1, match(m, a, y)) if m[a:a + 1] == "[" else [(x, y)]
            method = space is None and m[max(0, c.start() - 80):c.start()].rstrip()[-1:] == "."  # `x.y.name(`: only its arguments are read
            d = None
            if not method and self.size < MAX_FLAT and depth < MAX_DEPTH:
                d = self._function(f, name, space, c.start())
            if d and (d.file, d.start) in stack:
                d = None
            self._copy(f, cursor, p + 1)
            if d and d.params is not None:
                self._emit(")", ")", f, q)
                self._call(d, f, args, depth, stack)
            else:
                pos = p + 1
                for x, y in (listed if method else args):
                    self._copy(f, pos, x)
                    self._range(f, x, y, depth, stack)
                    # A function handed over by name (route handler, middleware, callback): its body, in its turn.
                    bare = re.fullmatch(r"\s*(?:\.\.\.)?([A-Za-z_$][\w$]*)(?:\s*\.\s*([A-Za-z_$][\w$]*))?\s*", m[x:y])
                    g = bare and depth < MAX_DEPTH and self._function(
                        f, bare.group(2) or bare.group(1), bare.group(1) if bare.group(2) else None, x)
                    if g and (g.file, g.start) not in stack:
                        self._call(g, f, [], depth, stack)
                    pos = y
                self._copy(f, pos, q + 1)
                if d:
                    self._call(d, f, [], depth, stack)
            cursor = i = q + 1
        self._copy(f, cursor, b)

    def _call(self, d, f, args, depth, stack):
        parent = self.current
        s = self._scope(parent, d.file, not d.top, d.start)
        self.current = s
        self._emit(OPEN, OPEN)
        t, m = self.src.text(d.file), self.src.mask(d.file)
        if d.params:
            for (x, y), (pa, pb) in zip(args, split_args(m, *d.params)):
                p = m[pa:pb]
                name = re.match(r"\s*(?:\.\.\.)?([A-Za-z_$][\w$]*)", p)
                brace = re.match(r"\s*\{", p)
                if brace:
                    k = match(p, brace.end() - 1)
                    pattern = p[:k + 1]
                elif name:
                    pattern = name.group(0).replace("...", "")
                else:
                    continue
                self._emit("let " + pattern + " = (", "let " + pattern + " = (")
                self.current = parent
                self._range(f, x, y, depth, stack)
                self.current = s
                self._emit(");", ");")
        s.sep = self.size
        self._emit(SEP, SEP)
        if d.arrow:
            self._emit("return (", "return (")
        self._range(d.file, d.body[0], d.body[1], depth + 1, stack + ((d.file, d.start),))
        if d.arrow:
            self._emit(");", ");")
        s.close = self.size
        self._emit(CLOSE, CLOSE)
        self.current = parent

    # names and values

    def scope_at(self, pos):
        """The scope a position reads its names from, and up to where."""
        best = self._owner(pos)
        while best is not self.root and best.open <= pos < best.sep:  # an argument belongs to the caller
            pos, best = best.open, best.parent or self.root
        return best, pos

    def find(self, name, pos):
        """(start, end, property) of the value a name has at a position."""
        s, at = self.scope_at(pos)
        places = self.names.get(name, [])
        while s:
            found = None
            for start, end, how in places:
                if not s.open <= start < min(at, s.close) or self._owner(end) is not s:
                    continue
                prop = None
                if how == "declared":
                    a = value_start(self.mask, end, s.close)
                elif how == "assigned":
                    a = end
                else:
                    k = match(self.mask, end - 1)
                    y = re.search(r"(?:([\w$]+)\s*:\s*)?(?<![\w$.])" + re.escape(name) + r"(?![\w$])(?!\s*:)", self.mask[end:k])
                    if not y:
                        continue
                    prop = y.group(1) or name
                    a = value_start(self.mask, k + 1, s.close)
                if a >= 0:
                    e = expr_end(self.mask, a)
                    if not (a <= pos < e):
                        found = (a, e, prop)
            if found:
                return found
            if s.local:
                at, s = s.open, s.parent
            else:
                break
        return self._file_value(name, s.file, s.at) if s else None

    def _owner(self, pos):
        """The innermost scope that holds a position."""
        s = self.scopes[max(0, bisect_right(self.opens, pos) - 1)]
        while s is not self.root and s.close < pos:
            s = self.outer[s]
        return s

    def _file_value(self, name, f, at):
        d = self.src.lookup(f, name, at)
        if not d or d.fn or not d.expr:
            return None
        key = (d.file, d.start)
        if key not in self.values:
            s = self.current = self._scope(None, d.file, False, d.start)
            self._emit(";", ";")
            a = self.size
            self.values[key] = (a, a, None)
            self._range(d.file, d.expr[0], d.expr[1], 1, ())
            self.values[key] = (a, self.size, None)
            self._emit(";", ";")
            s.close = self.size
            self._join()
        return self.values[key]

    def load(self):
        """Bring in every file-level value the text names, so that a search sees them."""
        done = 0
        while done < self.size and self.size < MAX_FLAT:
            end = self.size
            for x in list(IDENT.finditer(self.mask, done, end)):
                if x.group(1) not in KEYWORDS and x.group(1) not in BUILTINS:
                    self.find(x.group(1), x.start(1))
            done = end

    def trace(self, a, b, prop=None, seen=None):
        """What an expression is made of: ("str", text), ("env", NAME), ("num", n)
        and ("?", name) for what cannot be followed to one of those."""
        seen = set() if seen is None else seen
        if (a, b, prop) in seen:
            return set()
        if len(seen) > 300:
            return {("?", "a value built in too many steps")}
        seen.add((a, b, prop))
        m, t, out = self.mask, self.text, set()
        while a < b and m[a].isspace():
            a += 1
        while b > a and m[b - 1].isspace():
            b -= 1
        while a < b and m[a] == "(" and match(m, a, b) == b - 1:
            return self.trace(a + 1, b - 1, prop, seen)
        if prop:
            if ENV_OBJECT.fullmatch(m, a, b):
                return {("env", prop)}
            if m[a:a + 1] == "{" and match(m, a, b) == b - 1:
                v = self.key(a, prop)
                if v:
                    return self.trace(v[0], v[1], None, seen)
        i = a
        while i < b:
            c = m[i]
            if c in "\"'`":
                j = i + 1
                text = ""
                while j < b and m[j] != c:
                    if c == "`" and t.startswith("${", j):
                        if text:
                            out.add(("str", text))
                        text = ""
                        k = self._template_end(j + 2, b)
                        out |= self.trace(j + 2, k, None, seen)
                        j = k + 1
                        continue
                    text += t[j]
                    j += 1
                if text:
                    out.add(("str", text))
                i = j + 1
                continue
            if c == OPEN:  # reached only without its call: handlers handed over by name
                i = match(m, i, b) + 1
                continue
            e = ENV.match(m, i, b)
            if e:
                out.add(("env", e.group(1)))
                i = e.end()
                continue
            x = re.compile(r"[A-Za-z_$][\w$]*").match(m, i, b)
            if x:
                name = x.group(0)
                before = m[max(a, i - 40):i].rstrip()
                member = before.endswith(".") and not before.endswith("...")
                after = re.compile(r"\s*").match(m, x.end(), b).end()
                key = m[after:after + 1] == ":" and before[-1:] in ("{", ",")
                call = re.compile(r"\s*" + GENERIC + r"\(").match(m, x.end(), b)
                if name in ("as", "satisfies") and not member:
                    i = re.compile(r"[\s\w.<>\[\]|&]*").match(m, x.end(), b).end()
                    continue
                if call and not member:
                    q = match(m, call.end() - 1, b)
                    if m[q + 1:q + 2] == OPEN:
                        s = self.at_open[q + 1]
                        p = self._property(s.close + 1, b)
                        out |= self.returns(s, p, seen)
                        i = s.close + 1
                        continue
                    if name not in BUILTINS and name not in KEYWORDS:
                        out.add(("?", name))
                elif not member and not key and name not in KEYWORDS and name not in BUILTINS:
                    v = self.find(name, i)
                    if v:
                        out |= self.trace(v[0], v[1], v[2] or self._property(x.end(), b), seen)
                    else:
                        out.add(("?", name))
                i = x.end()
                continue
            x = re.compile(r"\d[\d_]*").match(m, i, b)
            if x:
                out.add(("num", int(x.group(0).replace("_", ""))))
                i = x.end()
                continue
            i += 1
        return out

    def _template_end(self, i, b):
        depth = 0
        while i < b:
            if self.mask[i] in PAIRS:
                i = match(self.mask, i, b)
            elif self.mask[i] == "}" and not depth:
                return i
            i += 1
        return b

    def _property(self, i, b):
        x = re.compile(r"\s*[?!]?\.\s*([A-Za-z_$][\w$]*)(?!\s*[(\w$])").match(self.mask, i, b)
        return x.group(1) if x else None

    def returns(self, scope, prop, seen):
        out = set()
        i = scope.sep + 1
        rx = re.compile(r"\breturn\b|" + OPEN)
        while True:
            x = rx.search(self.mask, i, scope.close)
            if not x:
                return out
            if x.group(0) == OPEN:
                i = match(self.mask, x.start(), scope.close) + 1
                continue
            e = expr_end(self.mask, x.end(), scope.close)
            out |= self.trace(x.end(), e, prop, seen)
            i = max(e, x.end())

    def key(self, brace, name):
        """The value range of a key of the object that opens at `brace`."""
        end = match(self.mask, brace)
        for a, b in split_args(self.mask, brace + 1, end):
            x = re.compile(r"""\s*(?:["'](\w+)["']|([\w$]+))\s*(:)?""").match(self.text, a, b)
            if x and (x.group(1) or x.group(2)) == name:
                return (x.end(), b) if x.group(3) else (x.start(2), x.end(2)) if x.group(2) else None
        return None

    def reach(self, a, b):
        """The text of a range and of every value it names."""
        todo, seen, out = [(a, b)], set(), []
        while todo and len(seen) < 300:
            r = todo.pop()
            if r in seen:
                continue
            seen.add(r)
            out.append(self.text[r[0]:r[1]])
            for x in IDENT.finditer(self.mask[r[0]:r[1]]):
                if x.group(1) not in KEYWORDS and x.group(1) not in BUILTINS:
                    v = self.find(x.group(1), r[0] + x.start(1))
                    if v:
                        todo.append(v[:2])
        return "\n".join(out)

    def decides(self, pos):
        """Whether what is computed at `pos` decides something: it is in a
        condition, or in a value (returned or named) that is read later."""
        m = self.mask
        for _ in range(60):
            s = self._owner(pos)
            i, condition = pos, None
            while i > s.sep and m[i - 1] not in ";{" + SEP:
                c = m[i - 1]
                if c == "}" and not re.match(r"\s*(?::[^=;]*)?=(?![=>])", m[i:pos]):
                    break  # the end of a block, not a destructuring pattern
                if c in CLOSERS:
                    i = match_back(m, i - 1)
                    continue
                if c in PAIRS:
                    if c == "(" and re.search(r"\b(?:if|while)\s*$", m[max(0, i - 12):i - 1]):
                        condition = i - 1
                        break
                elif c == "\n" and m[i:pos].strip() and not GOES_ON.search(m[max(0, i - 30):i - 1]) \
                        and not re.match(r"\s*(?:[.?:&|)]|$)", m[i:pos + 1]):
                    break
                i -= 1
            if condition is not None:
                a = match(m, condition) + 1
                b = match(m, a + len(m[a:]) - len(m[a:].lstrip())) if m[a:a + 80].lstrip()[:1] == "{" else expr_end(m, a, s.close)
                leaves = self._leaves(a, b, s)
                if not leaves and not self._assigns(a, b, s):
                    return False
                # In a function that was called, leaving it is not enough: what its caller does counts.
                if s is self.root or m[s.open - 1] != ")" or re.search(r"\bthrow\b", m[a:b]):
                    return True
                pos = s.open - 1
                continue
            text = m[i:pos]
            named = re.match(r"\s*(?:(?:const|let|var)\s+)?([\w$]+|\{[^}]*\})\s*(?::[^=;]*)?=(?![=>])", text)
            if named:
                end = expr_end(m, pos, s.close)
                for name in re.findall(r"[\w$]+", named.group(1)):
                    for x in re.finditer(r"(?<![\w$.])" + re.escape(name) + r"(?![\w$])", m[end:s.close]):
                        if self._owner(end + x.start()) is s or s.local:
                            if self.decides(end + x.start()):
                                return True
                return False
            if not re.match(r"\s*return\b", text):
                return False
            if s is self.root or s.parent is None:
                return True
            pos = s.open - 1  # the value the function returns: what does its caller do with it?
        return False

    def _leaves(self, a, b, s):
        """Whether an `if` with the body a:b changes what happens next: it (or
        its `else`) leaves, or the sign-in itself is inside it."""
        m = self.mask
        blocks = [(a, b)]
        other = re.compile(r"\s*\}?\s*;?\s*else\b\s*").match(m, b)
        if other:
            i = other.end()
            blocks.append((i, match(m, i) if m[i:i + 1] == "{" else expr_end(m, i, s.close)))
        for x, y in blocks:
            own, i = "", x
            while i < y:  # a `return` of a called function does not leave this one
                if m[i] == OPEN:
                    own += " throw " if re.search(r"\bthrow\b", m[i:match(m, i, y)]) else " "
                    i = match(m, i, y) + 1
                    continue
                own += m[i]
                i += 1
            if re.search(r"\b(?:return|throw)\b", own):
                return True
        end = blocks[-1][1]
        return any(SESSION.search(self.text[x:y]) for x, y in blocks) and not SESSION.search(self.text[end:s.close])

    def _assigns(self, a, b, s):
        """`if (bad) ok = false;`: whether the name it sets decides something later."""
        m = self.mask
        for x in re.finditer(r"(?<![\w$.])([A-Za-z_$][\w$]*)\s*=(?![=>])", m[a:b]):
            name, after = x.group(1), a + x.end()
            for y in re.finditer(r"(?<![\w$.])" + re.escape(name) + r"(?![\w$])", m[after:s.close]):
                if after + y.start() > b and self.decides(after + y.start()):
                    return True
        return False

    def calls(self, name, end=None):
        """[(position, argument ranges)] of the calls to a function name (a pattern)."""
        out = []
        for x in re.finditer(r"(?<![\w$])(" + name + r")\s*" + GENERIC + r"\(", self.mask[:end]):
            q = match(self.mask, x.end() - 1)
            if self.mask[q + 1:q + 2] == OPEN:
                s = self.at_open[q + 1]
                args = []
                for y in re.finditer(r"\blet\s+(?:[\w$]+|\{[^}]*\})\s*=\s*\(", self.mask[s.open:s.sep]):
                    k = s.open + y.end() - 1
                    if self._owner(k) is s:
                        args.append((k + 1, match(self.mask, k)))
            else:
                args = split_args(self.mask, x.end(), q)
            out.append((x.start(1), args))
        return out

    def params(self, name, near):
        """The values given to a request parameter: [("lit", text) or (start, end)].
        As a key it counts only in an object that also has one of `near`."""
        out = []
        t, m = self.text, self.mask
        word = re.escape(name)
        for x in re.finditer(r"(?<![\w$.\"'])([\"']?)" + word + r"\1\s*([:,}])", t):
            # An object key: code before it, and not a destructuring pattern.
            before = m[:x.start()].rstrip()[-1:]
            if before not in ("{", ",") or m[x.end(2) - 1] != x.group(2):
                continue
            brace = self._enclosing(x.start())
            if brace < 0:
                continue
            end = match(m, brace)
            if re.match(r"\s*(?::[^=;]*)?=(?![=>])", m[end + 1:end + 80]):
                continue
            if not any(self.key(brace, k) for k in near):
                continue
            if x.group(2) == ":":
                out.append((x.end(), expr_end(m, x.end())))
            elif not x.group(1):
                out.append((x.start(), x.start() + len(name)))
        for x in re.finditer(r"(?:\.\s*(?:set|append)\s*\(|\[)\s*([\"'`])" + word + r"\1\s*,", t):
            out.append((x.end(), expr_end(m, x.end())))
        for x in re.finditer(r"[?&\"'`]" + word + r"=", t):
            if m[x.start() + 1:x.end()].strip():
                continue  # code, not text
            if t.startswith("${", x.end()):
                out.append((x.end() + 2, self._template_end(x.end() + 2, len(m))))
            else:
                y = re.compile(r"[^&\"'`$\s]*").match(t, x.end())
                rest = t[y.end():y.end() + 1]
                if not y.group(0) and rest in "\"'" and re.match(r"\s*\+", t[y.end() + 1:y.end() + 10]):
                    k = t.index("+", y.end()) + 1
                    out.append((k, expr_end(m, k)))
                else:
                    out.append(("lit", y.group(0)))
        return out

    def _enclosing(self, i):
        depth = 0
        for j in range(i - 1, max(-1, i - 6000), -1):
            c = self.mask[j]
            if c in CLOSERS:
                depth += 1
            elif c in PAIRS:
                if not depth:
                    return j if c == "{" else -1
                depth -= 1
        return -1

    def leaves(self, value):
        return {("str", value[1])} if value[0] == "lit" else self.trace(*value)


# --- where a route is -------------------------------------------------------------------

METHOD_CALL = re.compile(r"\.\s*(get|all)\s*" + GENERIC + r"\(\s*([\"'`])(/[^\"'`]*|)\2")


def join_path(*parts):
    return "/" + "/".join(p.strip("/") for p in parts if p.strip("/"))


class Routes:
    """The registrations of a Hono-like router, with the prefix of each sub-app."""

    def __init__(self, src):
        self.src, self.mounts, self.items, self.base = src, {}, [], {}
        for f in src.files:
            t, m = src.text(f), src.mask(f)
            for x in re.finditer(r"\.\s*basePath\(\s*[\"'`](/[^\"'`]*)[\"'`]", t):
                owner = self.owner(f, x.start())
                self.base[(f, owner)] = x.group(1)
            for x in re.finditer(r"\.\s*route\(\s*[\"'`](/[^\"'`]*)[\"'`]\s*,\s*([\w$]+)\s*\)", t):
                d = src.lookup(f, x.group(2), x.start())
                if d:
                    self.mounts.setdefault((d.file, d.name), []).append((f, self.owner(f, x.start()), x.group(1)))
            for x in METHOD_CALL.finditer(t):
                if m[x.start()] != ".":
                    continue
                p = m.index("(", x.start(1))
                if not self.registers(f, p):
                    continue
                self.items.append((f, self.owner(f, x.start()), x.group(3), x.start(), match(m, p) + 1))

    def registers(self, f, p):
        """`get("/x", ..., handler)` of a router; not a client's or a Map's `get("/x")`."""
        m = self.src.mask(f)
        args = split_args(m, p + 1, match(m, p))
        if len(args) < 2:
            return False
        last = m[args[-1][0]:args[-1][1]].strip()
        if last[:1] == "[":
            return self.functions(f, last, p)
        if last[:1] in ("{", '"', "'", "`"):
            return False
        d = re.fullmatch(r"[\w$]+", last) and self.src.lookup(f, last, p)
        if d and not d.fn and d.file == f:
            value = m[d.expr[0]:d.expr[1]].strip()
            return self.functions(f, value, p) if value[:1] == "[" else value[:1] != "{"
        return True

    def functions(self, f, value, p):
        """Whether a list holds functions: a list of middleware and handler."""
        if re.search(r"=>|\bfunction\b", value):
            return True
        found = (self.src.lookup(f, n, p) for n in re.findall(r"(?<![\w$.])[A-Za-z_$][\w$]*", value))
        return any(d and d.fn for d in found)

    def owner(self, f, pos):
        m = self.src.mask(f)
        x = re.search(r"([\w$]+)\s*$", m[max(0, pos - 80):pos])
        if x and self.src.lookup(f, x.group(1), pos):
            d = self.src.lookup(f, x.group(1), pos)
            return d.name
        around = [d for d in self.src.defs(f) if d.start <= pos < d.end and d.expr]
        return min(around, key=lambda d: d.end - d.start).name if around else ""

    def prefixes(self, f, owner, hops=0):
        base = self.base.get((f, owner), "")
        ups = self.mounts.get((f, owner), [])
        if not ups or hops > 5:
            return [base]
        return [join_path(p, at, base) for pf, po, at in ups for p in self.prefixes(pf, po, hops + 1)]

    def find(self, path):
        out = []
        for f, owner, lit, a, b in self.items:
            if any(join_path(p, lit) == join_path(path) for p in self.prefixes(f, owner)):
                out.append((f, a, b))
        return out


def unroll(route, src, routes):
    """Every place that serves a route, unrolled."""
    path = route["route"].split(" ", 1)[-1]
    found = routes.find(path)
    if not found and route.get("handler"):
        f, _, name = route["handler"].partition(":")
        f = os.path.normpath(f)
        if os.path.isfile(os.path.join(src.root, f)):
            d = next((d for d in src.defs(f) if d.name == name and d.fn), None) or src.exported(f, name)
            if d and d.fn:
                found = [(d.file, d.body[0], d.body[1])]
    if not found:
        # `if (url.pathname === "/x") return callback(request, env)`
        rx = re.compile(r"""(?:===?\s*(["'`])%s\1|(["'`])%s\2\s*===?|\bcase\s+(["'`])%s\3\s*:)""" % ((re.escape(path),) * 3))
        for f in src.files:
            m = src.mask(f)
            for x in rx.finditer(src.text(f)):
                i = x.end()
                # Past the condition, to the statement it guards.
                while i < len(m) and m[i] not in "{;\n":
                    if m[i] in PAIRS:
                        i = match(m, i)
                    i += 1
                if i < len(m) and m[i] == "\n":
                    i = re.compile(r"\s*").match(m, i).end()
                end = match(m, i) + 1 if m[i:i + 1] == "{" else expr_end(m, i)
                found.append((f, x.end(), max(end, x.end())))
    flats = [Flat(src, *x) for x in found]
    for f in flats:
        f.load()
    return flats


# --- wrangler ------------------------------------------------------------------------------

WRANGLER = re.compile(r"wrangler[\w.-]*\.(?:toml|jsonc?)")
NOT_PRODUCTION = re.compile(r"(?:^|[._-])(?:preview|pr|dev|development|test|tests|testing|local|e2e|ci)(?:[._-]|$)", re.I)


def wrangler_files(root, skip):
    out = []
    for dp, dns, fns in os.walk(root):
        dns[:] = [d for d in dns if d not in skip]
        out += [os.path.relpath(os.path.join(dp, fn), root) for fn in fns if WRANGLER.fullmatch(fn)]
    return sorted(out)


def settings(root, f, code):
    """{dotted key: value} of a wrangler file (text of simple values; enough for the keys read here)."""
    text = code(os.path.join(root, f))
    out = {}
    if not f.endswith(".toml"):
        try:
            data = json.loads(re.sub(r",(\s*[}\]])", r"\1", text))
        except ValueError:
            return None

        def walk(v, at):
            if isinstance(v, dict):
                for k, x in v.items():
                    walk(x, at + [k])
            elif not isinstance(v, list):
                out[".".join(at)] = v
        walk(data, [])
        return out

    def value(v):
        v = v.strip()
        return {"true": True, "false": False}.get(v, v.strip("\"'"))

    section = ""
    for line in text.splitlines():
        s = re.match(r"\s*\[\[?\s*([^\]]+?)\s*\]", line)
        if s:
            section = re.sub(r"[\"'\s]", "", s.group(1)) + "."
            continue
        kv = re.match(r"\s*([\w.\"'-]+)\s*=\s*(.+)$", line)
        if not kv:
            continue
        key = section + re.sub(r"[\"']", "", kv.group(1))
        raw = kv.group(2).strip()
        if raw.startswith("{"):
            at = [key]  # an inline table, with the ones inside it
            for k, v in re.findall(r"([\w.-]+)\s*=\s*(\{|\"[^\"]*\"|'[^']*'|[\w.-]+)|\}", raw):
                if v == "{":
                    at.append(f"{at[-1]}.{k}")
                elif k:
                    out[f"{at[-1]}.{k}"] = value(v)
                elif len(at) > 1:
                    at.pop()
        else:
            out[key] = value(raw)
    return out


# --- the rules -------------------------------------------------------------------------------

TOKENS = r"(?:access|refresh|id)_?token"
# What a sign-in leaves behind: a cookie or a stored session.
SESSION = re.compile(r"\bset(?:Signed)?Cookie\s*\(|set-cookie|\.\s*(?:prepare|put)\s*\(", re.I)
GOOGLE_FILE = re.compile(r"googleapis\.com|accounts\.google\.com|\bGOOGLE_")
TOKEN = re.compile(r"\b" + TOKENS + r"\b", re.I)
TOKEN_COLUMN = re.compile(r"\b(?:access_token|refresh_token|id_token)\b\s+(?:text|varchar|blob|char)\b|"
                          r"\b(?:INSERT\s+(?:OR\s+\w+\s+)?INTO|REPLACE\s+INTO|UPDATE)\b[^;\"'`]*\b(?:access_token|refresh_token|id_token)\b", re.I)
SINK = re.compile(r"\.\s*(?:bind|put|setItem|values)\s*\(|\bconsole\s*\.\s*\w+\s*\(|\bset(?:Signed)?Cookie\s*\(|"
                  r"\.\s*(?:info|warn|error|debug|log)\s*\(")
BROWSER_TOKEN = re.compile(r"accounts\.google\.com/gsi/client|\bgoogle\s*\.\s*accounts\s*\.\s*id\b|\bg_id_(?:onload|signin)\b|"
                           r"\.\s*(?:query|get|param)\s*\(\s*[\"'](?:id_token|credential)[\"']")
OTHER_OVERRIDE = re.compile(r"(?<![\w$])(?:[\w$]+\s*[?!]?\.\s*)*env\s*[?!]?\.\s*((?:GOOGLE|OIDC|OAUTH)_?\w*(?:URL|ENDPOINT|ORIGIN|BASE|HOST|ISSUER))\b")
OWN_ADDRESS = re.compile(r"REDIRECT|CALLBACK")
LOG = re.compile(r"\bconsole\s*\.\s*\w+\s*\(|\.\s*(?:info|warn|error|debug|log)\s*\(")
LOGS_ADDRESS = re.compile(r"\bconsole\s*\.\s*\w+\s*\(")
LIMIT = re.compile(r"\b(\w+)\s*\.\s*limit\(\s*\{")
DB_ALIAS = re.compile(r"\b(?:const|let|var)\s+[\w$]+\s*(?::[^=;]*)?=\s*(?:[\w$]+\s*\.\s*)*env\s*\.\s*DB\s*(?=[;\n])")
FAKE = re.compile(r"(?<![A-Za-z])(?:fake|mock|stub|dummy|dev|test|preview)[-_]?(?:login|sign[-_]?in|auth|session|google|user)", re.I)
HOST_CHECK = re.compile(r"\bhost(?:name)?\b", re.I)
COMPARES = re.compile(r"[!=]==?|\.\s*(?:includes|has|test|endsWith)\s*\(")


def no_alias(text):
    """The text without `const db = env.DB`: another name for the binding reads nothing."""
    return DB_ALIAS.sub(lambda x: " " * len(x.group(0)), text)


def words(operand):
    """The lower-case words of the last name of `a.b.cookieState`."""
    x = re.findall(r"[A-Za-z][A-Za-z0-9]*", re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", re.split(r"\.|\[", operand)[-1]).replace("_", " "))
    return {w.lower() for w in x}


OPERAND = r"[\w$.?!]+(?:\[\s*[\"']\w+[\"']\s*\])?"
LITERAL = re.compile(r"^(?:[\"'`]|null\b|undefined\b|true\b|false\b|void\b|-?\d)")


def operand(flat, i, after):
    """(text, start, end, names) of the operand that starts (after) or ends at i:
    `a.b`, `a["b"]`, a literal, or a call, named by its fixed texts too:
    `c.req.query("state")`."""
    t, m = flat.text, flat.mask
    if after:
        x = re.compile(r"\s*(?:await\s+)?(" + OPERAND + r"|([\"'`])[^\"'`\n]*\2)").match(t, i)
        if not x:
            return "", i, i, set()
        a, b = x.span(1)
        if m[b:b + 1] == "(":
            b = match(m, b) + 1
    else:
        b = i
        while b > 0 and m[b - 1].isspace():
            b -= 1
        k = match_back(m, b - 1) if m[b - 1:b] == ")" else b
        x = re.search(r"(" + OPERAND + r"|([\"'`])[^\"'`\n]*\2)$", t[max(0, k - 200):k])
        if not x:
            return "", b, b, set()
        a = max(0, k - 200) + x.start(1)
    text = t[a:b]
    if LITERAL.match(text):
        return text, a, b, set()
    p = m.find("(", a, b)
    names = words(t[a:p if p >= 0 else b])
    for y in re.finditer(r"[\"'`]([\w-]+)[\"'`]", text) if p >= 0 else ():
        names |= words(y.group(1).replace("-", "_"))
    return text, a, b, names


def comparisons(flat, names, end=None):
    """[(position, other side, its range)] where a name with one of `names` is
    compared for equality with something else."""
    t, m, out = flat.text, flat.mask, []
    for x in re.finditer(r"(?<![<>=!])[!=]==?(?![=>])", m[:end or flat.main]):
        left, right = operand(flat, x.start(), False), operand(flat, x.end(), True)
        if left[0] == right[0] or right[0] == "typeof" or re.search(r"\btypeof\s+$", t[max(0, left[1] - 12):left[1]]):
            continue
        for mine, other in ((left, right), (right, left)):
            if mine[3] & names:
                out.append((x.start(), other[0], other[1:3] if other[0] else None))
                break
    for pos, args in flat.calls(r"\w*(?:[eE]qual|[cC]ompare|[sS]ame|[mM]atch)\w*", end or flat.main):
        if len(args) >= 2:
            sides = [operand(flat, a, True) for a, _ in args[:2]]
            for mine, other in (sides, sides[::-1]):
                if mine[3] & names and mine[0] != other[0]:
                    out.append((pos, other[0], other[1:3]))
                    break
    return sorted(out, key=lambda c: c[0])


def memberships(flat, names):
    """[(position, receiver range)] of `[...].includes(claims.iss)` and `SET.has(...)`."""
    out = []
    for x in re.finditer(r"\.\s*(?:includes|has)\(\s*(" + OPERAND + r")\s*(?:as\s+\w+\s*)?\)", flat.text[:flat.main]):
        if not words(x.group(1)) & names:
            continue
        i = x.start() - 1
        while i > 0 and flat.mask[i].isspace():
            i -= 1
        if flat.mask[i] in CLOSERS:
            a = match_back(flat.mask, i)
        else:
            a = i
            while a > 0 and re.match(r"[\w$.]", flat.mask[a - 1]):
                a -= 1
        out.append((x.start(), (a, i + 1)))
    return out


def number(text):
    total = 1
    for part in text.split("*"):
        total *= int(part.strip().replace("_", ""))
    return total


def plain(flat, a, b, seen=()):
    """The code of a range with every name replaced by its value, down to
    `exp`, the clock and numbers; None when some name cannot be followed."""
    m, out, i = flat.mask, "", a
    while i < b:
        x = re.compile(r"[A-Za-z_$][\w$]*").match(m, i, b)
        if not x:
            if m[i] in "\"'`" + OPEN:
                return None
            n = re.compile(r"\d[\d_]*").match(m, i, b)
            out += n.group(0) if n else m[i]
            i = n.end() if n else i + 1
            continue
        name, i = x.group(0), x.end()
        if out.rstrip().endswith(".") or name in ("Date", "Math", "Number", "new"):
            out += name
            continue
        claim = re.compile(r"(?:\s*[?!]?\.\s*[\w$]+)*?\s*[?!]?\.\s*exp\b!?").match(m, i, b)
        if name == "exp" or claim:
            out += "exp"
            i = claim.end() if claim else i
            continue
        if name in ("as", "number"):
            continue
        call = re.compile(r"\s*\(").match(m, i, b)
        if call:
            q = match(m, call.end() - 1)
            if m[q + 1:q + 2] != OPEN:
                return None
            s = flat.at_open[q + 1]
            back = [y.end() for y in re.finditer(r"\breturn\b", m[s.sep:s.close])]
            value = (s.sep + back[0], expr_end(m, s.sep + back[0], s.close)) if len(back) == 1 else None
            i = s.close + 1
        else:
            v = flat.find(name, i - 1)
            if v and v[2] == "exp":
                out += "exp"
                continue
            value = v[:2] if v and not v[2] else None
        inner = plain(flat, *value, seen + (value,)) if value and value not in seen and len(seen) < 12 else None
        if inner is None:
            return None
        out += "(" + inner + ")"
    return out


def expiry_checks(flat):
    """[(position, tolerance in seconds or None)] of the comparisons of `exp`
    with the clock; None when the tolerance cannot be read."""
    out = []
    m = flat.mask
    for x in re.finditer(r"(?<![=<>-])[<>]=?(?![<>])", m[:flat.main]):
        a, b = x.start(), x.end()
        while a > 0 and m[a - 1] not in ";{}&|?,=:" + SEP + OPEN:
            if m[a - 1] in CLOSERS:
                a = match_back(m, a - 1)
            elif m[a - 1] in PAIRS:
                break
            else:
                a -= 1
        a += len(m[a:b]) - len(re.sub(r"^\s*(?:return|!)?\s*", "", m[a:b]))
        while b < flat.main and m[b] not in ";{}&|?,:" + SEP:
            if m[b] in PAIRS:
                b = match(m, b) + 1
            elif m[b] in CLOSERS:
                break
            else:
                b += 1
        sides = [plain(flat, a, x.start()), plain(flat, x.end(), b)]
        if None in sides:
            if re.search(r"\bexp\b", m[a:b] + (sides[0] or "") + (sides[1] or "")):
                out.append((x.start(), None))
            continue
        text = " ; ".join(sides)
        if not re.search(r"\bexp\b", text) or not re.search(r"\bDate\b", text):
            continue  # `exp <= 0` says nothing about the time
        while True:  # "(60) * (60)" is a product
            text, n = re.subn(r"\(\s*(\d[\d_]*(?:\s*\*\s*\d[\d_]*)*|exp)\s*\)", r"\1", text)
            if not n:
                break
        text, ms = re.subn(r"\bexp\s*\*\s*1_?000\b(?!\s*\*)", "exp", text)
        text = re.sub(r"/\s*1_?000\b(?!\s*\*)", "", text)
        # Every number left counts, added up: more than one tolerance is a longer one.
        total = sum(number(n) for n in re.findall(r"(?<![\w.])\d[\d_]*(?:\s*\*\s*\d[\d_]*)*", text))
        out.append((x.start(), total / (1000 if ms else 1)))
    return out


def check_config(cfg):
    errs = []
    routes = cfg.get("routes") or []
    kinds = [r.get("kind") for r in routes]
    if METHOD not in (cfg.get("methods") or []):
        if KINDS & set(kinds):
            errs.append(f"kinds {START} and {CALLBACK} need \"{METHOD}\" in methods")
        return errs
    for k in (START, CALLBACK):
        if k not in kinds:
            errs.append(f"{METHOD} needs a route of kind {k}")
    for r in routes:
        if r.get("kind") in KINDS:
            if not str(r.get("route", "")).startswith("GET "):
                errs.append(f"route {r.get('route')}: kind {r['kind']} is a GET (Google answers in the query)")
            if r.get("public") is False:
                errs.append(f"route {r.get('route')}: kind {r['kind']} is always public")
    fake = cfg.get("fake_login")
    if fake is None:
        errs.append("fake_login is missing: false, or {\"file\", \"marker\", \"route\"} of the sign-in used in previews and tests")
    elif fake is not False:
        miss = [k for k in ("file", "marker", "route") if not (isinstance(fake, dict) and isinstance(fake.get(k), str) and fake[k])]
        if miss:
            errs.append("fake_login needs " + ", ".join(miss) + " (texts), or must be false")
        elif len(fake["marker"]) < 8 or not fake["route"].startswith("/"):
            errs.append("fake_login: marker has at least 8 characters and route starts with \"/\"")
    return errs


class Check:
    def __init__(self, cfg, root, srcs, fnd, code, skip, d1_use, local_guard):
        self.cfg, self.root, self.srcs, self.fnd, self.code = cfg, root, srcs, fnd, code
        self.d1_use, self.local_guard = d1_use, local_guard
        self.src = Source(root, srcs, code)
        self.routes = Routes(self.src)
        self.wranglers = wrangler_files(root, skip)
        self.conf = {f: settings(root, f, code) for f in self.wranglers}
        self.callbacks = [r["route"].split(" ", 1)[-1] for r in cfg["routes"] if r.get("kind") == CALLBACK]
        self.flats = {}
        self.reported = set()

    def flat(self, r):
        if r["route"] not in self.flats:
            self.flats[r["route"]] = unroll(r, self.src, self.routes)
        return self.flats[r["route"]]

    def add(self, subject, where, msg):
        self.fnd.add("A8", subject, where, msg)

    def run(self):
        for r in self.cfg["routes"]:
            if r.get("kind") in KINDS:
                for flat in self.flat(r):
                    if flat.size >= MAX_FLAT:
                        self.add(f"size:{r['route']}", flat.where(0), "the handler with everything it calls is too long to be read: split the login from the rest")
                    self.limiter(r["route"], flat)
                    self.said(r["route"], flat)
                    (self.start if r["kind"] == START else self.callback)(r["route"], flat)
        self.override()
        self.tokens()
        self.logs()
        self.fake()

    def limiter(self, name, flat):
        """One key per client: a fixed key is a ceiling for everyone."""
        for x in LIMIT.finditer(flat.mask[:flat.main]):
            v = flat.key(flat.mask.index("{", x.start()), "key")
            text = flat.reach(*v).lower() if v else ""
            if "cf-connecting-ip" not in text or "x-forwarded-for" in text:
                self.add(f"ratelimit-key:{name}", flat.where(x.start()),
                         "the key of the rate limit must hold the client's address (the cf-connecting-ip header): with a fixed key one person locks everyone out")
                return

    def said(self, name, flat):
        """What the route logs is fixed words: nothing of the request, the claims or the answer."""
        for x in LOG.finditer(flat.mask[:flat.main]):
            q = match(flat.mask, x.end() - 1)
            harmless = re.compile(r"(?<![\w$.])[\w$]+\s*[?!]?\.\s*(?:status|ok)\b(?!\s*\()")
            pieces, at = [], x.end()
            for h in harmless.finditer(flat.mask, x.end(), q):
                pieces.append((at, h.start()))
                at = h.end()
            leaves = {y for a, b in pieces + [(at, q)] for y in flat.trace(a, b)}
            lost = sorted(str(v) for k, v in leaves if k in ("?", "env"))
            if lost:
                self.add(f"log-private:{name}", flat.where(x.start()),
                         f"the route logs something that is not a fixed word (it comes from `{lost[0]}`): the address, the code, the state and the claims never go to a log")
                return

    # 1. the request
    def start(self, name, flat):
        at = flat.where(0)
        near = ("response_type", "client_id", "code_challenge", "scope")

        def say(what, msg):
            self.add(f"{what}:{name}", at, msg)

        def fixed(param):
            """The texts a parameter may have, or None when it is not fixed text."""
            texts = set()
            for v in flat.params(param, near):
                leaves = flat.leaves(v)
                if not leaves or any(k != "str" for k, _ in leaves):
                    return None
                texts.add(" ".join(sorted(s for _, s in leaves)))
            return texts

        if AUTH_URL not in flat.text:
            say("endpoint", f"the request does not go to {AUTH_URL}")
        if fixed("response_type") != {"code"}:
            say("response-type", "response_type must be the fixed text \"code\" (authorization code flow)")
        mode = fixed("response_mode")
        if mode is None or mode - {"query"}:
            say("response-mode", "response_mode, when sent, must be the fixed text \"query\"")
        scope = fixed("scope")
        asked = {w for s in scope or [] for w in re.split(r"[\s+]+|%20", s) if w}
        if asked != SCOPES:
            say("scope", "scope must be fixed text with exactly openid, email and profile")
        for p in ("state", "nonce"):
            if not any(k in ("?", "env") or not isinstance(v, str) for val in flat.params(p, near)
                       for k, v in (flat.leaves(val) or {("?", "")})):
                say(p, f"the request does not carry a `{p}` made for this attempt")
        if not flat.params("code_challenge", near) or fixed("code_challenge_method") != {"S256"} or "SHA-256" not in flat.text.upper():
            say("pkce", "PKCE is missing: code_challenge (SHA-256 of the verifier) with code_challenge_method \"S256\"")
        self.redirect_uri(name, flat, near)

    def redirect_uri(self, name, flat, near):
        values = flat.params("redirect_uri", near)
        if not values:
            self.add(f"redirect-uri:{name}", flat.where(0), "redirect_uri is not sent")
        for v in values:
            leaves = flat.leaves(v)
            where = flat.where(0 if v[0] == "lit" else v[0])
            lost = sorted(x for k, x in leaves if k == "?")
            if lost or not leaves:
                self.add(f"redirect-uri:{name}", where,
                         "redirect_uri must be a constant (fixed text or a wrangler variable), never built from the request; "
                         "not a constant here: " + (", ".join(f"`{x}`" for x in lost[:3]) or "the value"))
                return
            texts = [str(x) for k, x in leaves if k != "env"]
            names = [x for k, x in leaves if k == "env"]
            # The texts alone, or with the variables of each environment.
            places = [(p, c, live) for p, c, live in self.environments(flat.root.file)] if names else [("", {}, True)]
            wrong = "" if any(live for _, _, live in places) else "no production environment in the wrangler config sets " + names[0]
            for place, values, live in places:
                lost = [n for n in names if n not in values]
                if lost:
                    # A preview may get it from the command line; production may not.
                    wrong = wrong or (f"{lost[0]} is not in the vars of {place}" if live else "")
                elif not self.own_address(texts + [str(values[n]) for n in names], live):
                    wrong = wrong or (f"the value in {place} is not it" if place else "the text is not it")
            if wrong:
                self.add(f"redirect-uri:{name}", where,
                         f"redirect_uri must be the exact https address of the declared oauth_callback route ({wrong})")
                return

    def own_address(self, parts, live):
        """An address in one text, or an origin and a path."""
        base = [p for p in parts if re.match(r"https?://", p)]
        path = [p for p in parts if p.startswith("/")]
        if len(base) != 1 or len(path) > 1 or len(parts) != len(base) + len(path):
            return False
        try:
            u = urlsplit(base[0])
        except ValueError:
            return False
        if path and u.path not in ("", "/"):
            return False
        local = not live and u.scheme == "http" and u.hostname in ("127.0.0.1", "localhost")
        return bool(u.hostname) and "@" not in u.netloc and not u.query and not u.fragment and (u.scheme == "https" or local) \
            and (path[0] if path else u.path) in self.callbacks

    def environments(self, file):
        """[(name, vars, is production)] of the wrangler configs whose entry brings in a file (all, if none does)."""
        out = []
        for f, c in self.conf.items():
            c = c or {}
            entry = c.get("main")
            entry = os.path.normpath(os.path.join(os.path.dirname(f), entry)) if isinstance(entry, str) else None
            envs = {""} | {k.split(".")[1] for k in c if k.startswith("env.") and k.count(".") > 1}
            for e in sorted(envs):
                at = f"env.{e}.vars." if e else "vars."
                values = {k[len(at):]: v for k, v in c.items() if k.startswith(at)}
                out.append((f"{f} (env.{e})" if e else f, values, not NOT_PRODUCTION.search(e or os.path.basename(f)),
                            bool(entry) and file in self.bundle([entry])[0]))
        mine = [x for x in out if x[3]]
        return [x[:3] for x in mine or out]

    # 3 and 4. the callback, in order, and the claims
    def callback(self, name, flat):
        at = flat.where(0)
        end = flat.main
        near = ("grant_type", "client_secret", "code_verifier")

        def say(what, msg, pos=None):
            self.add(f"{what}:{name}", at if pos is None else flat.where(pos), msg)

        limiter = next((x.start() for x in LIMIT.finditer(flat.mask[:end])), None)
        if limiter is not None and not flat.decides(limiter):
            say("ignored-ratelimit", "the answer of the rate limit is not used in any condition", limiter)
        # The exchange: the fetch that goes to Google's token endpoint, or that sends the code.
        exchange = None
        for pos, args in flat.calls(r"fetch", end):
            if args:
                leaves = flat.trace(*args[0])
                google = any(k == "str" and v in (TOKEN_ORIGIN, TOKEN_URL) for k, v in leaves)
                body = flat.reach(args[0][0], args[-1][1])
                if google or "authorization_code" in body:
                    exchange = (pos, args, leaves, body)
                    break
        # The state, compared with the one kept in the cookie.
        states = [c for c in comparisons(flat, {"state"}) if not LITERAL.match(c[1])]
        cookie = re.search(r"cookie", flat.text[:end], re.I)
        if not states or not cookie:
            say("state", "the callback never compares the `state` it received with the one in the cookie")
        else:
            pos = states[0][0]
            if not any(flat.decides(c[0]) for c in states):
                say("ignored-state", "the state is compared, but nothing is decided by the result (a refusal returns or throws)", pos)
            if limiter is None or limiter > pos:
                say("order-ratelimit", "the rate limit must come first in the callback, before the state is compared", pos)
            if exchange and pos > exchange[0]:
                say("order-state", "the state must be compared before the code is exchanged", pos)
        if not exchange:
            say("exchange", f"no exchange of the code on the server: fetch(\"{TOKEN_URL}\") with grant_type authorization_code "
                "(a login library hides it from this check)")
        else:
            self.exchange(name, flat, exchange, near, say)
        after = exchange[0] if exchange else 0
        claims = self.claims(flat, near, say, after)
        d1 = self.d1_use.search(no_alias(flat.mask[:end]))
        if d1 and exchange and d1.start() < exchange[0]:
            say("order-d1", "D1 is used before the code is exchanged (order: rate limit, state, exchange, claims, D1)", d1.start())
        elif d1 and claims and d1.start() < max(claims):
            say("order-d1", "D1 is used before every claim is checked (order: rate limit, state, exchange, claims, D1)", d1.start())
        # 8. headers and the event
        for header, value in (("cache-control", "no-store"), ("referrer-policy", "no-referrer")):
            if not re.search(header + r"[\"'`]?\s*[,:\]]\s*=?\s*[\"'`][^\"'`]*(?<![\w-])" + value + r"(?![\w-])", flat.text, re.I):
                say(header, f"the callback must answer with {header}: {value}")

    def exchange(self, name, flat, exchange, near, say):
        pos, args, leaves, body = exchange
        texts = {v for k, v in leaves if k == "str"}
        joined = any(v.startswith(TOKEN_URL) for v in texts) or (TOKEN_ORIGIN in texts and "/token" in texts)
        foreign = [v for v in texts if re.match(r"https?:", v) and not re.match(
            re.escape(TOKEN_ORIGIN) + r"(?:/token)?$|http://(?:127\.0\.0\.1|localhost)(?::\d+)?(?:/|$)", v)]
        if not joined or foreign or any(k == "?" or (k == "env" and v != OVERRIDE) for k, v in leaves):
            say("token-endpoint", f"the token endpoint must be the constant {TOKEN_URL} ({OVERRIDE} is the only override, for tests)", pos)
        if not re.search(r"\bredirect[\"']?\s*:\s*[\"'`](?:manual|error)[\"'`]", body):
            say("token-redirect", "the exchange must not follow redirects: fetch(..., { redirect: \"manual\" })", pos)
        if not re.search(r"\bsignal\b", body) or not re.search(r"AbortSignal\s*\.\s*timeout\(|\bsetTimeout\(", flat.text):
            say("token-timeout", "the exchange needs a time limit: fetch(..., { signal: AbortSignal.timeout(ms) })", pos)
        secret = [flat.leaves(v) for v in flat.params("client_secret", near)]
        if not secret:
            say("client-secret", "the exchange does not send client_secret", pos)
        for s in secret:
            if not s or any(k != "env" for k, _ in s):
                say("client-secret", "client_secret must come from a secret (env), never from the source", pos)
                break
            kept = [f for f, c in self.conf.items() for key in c or {} if key.split(".")[-1] in {v for _, v in s}]
            if kept:
                self.add(f"client-secret:{name}", kept[0], "client_secret is a plain variable in the wrangler config: it must be a secret")
                break
        if not flat.params("code_verifier", near):
            say("pkce", "the exchange does not send code_verifier", pos)
        if not any(flat.leaves(v) == {("str", "authorization_code")} for v in flat.params("grant_type", near)):
            say("grant-type", "grant_type must be the fixed text \"authorization_code\"", pos)
        self.redirect_uri(name, flat, near)

    def claims(self, flat, near, say, after):
        """Checks the four claims; the position of each one that was found."""
        found = []
        client = {v for p in flat.params("client_id", near) for v in flat.leaves(p) if v[0] in ("env", "str")}
        library = {}
        for pos, args in flat.calls(r"jwtVerify", flat.main):
            brace = args and re.compile(r"\s*\{").match(flat.mask, args[-1][0], args[-1][1])
            if brace:
                for k in ("issuer", "audience", "clockTolerance"):
                    v = flat.key(brace.end() - 1, k)
                    if v:
                        library[k] = (pos, v)
                library["exp"] = (pos, None)

        def value(names, option):
            """[(position, leaves)] of what a claim is compared with."""
            out = [(p, flat.trace(*rng) if rng else {("?", "")}) for p, other, rng in comparisons(flat, names)
                   if other not in ("null", "undefined", '""', "''")]
            out += [(p, flat.trace(*rng)) for p, rng in memberships(flat, names)]
            if option in library:
                out.append((library[option][0], flat.trace(*library[option][1])))
            return sorted(out, key=lambda x: x[0])

        iss = value({"iss", "issuer"}, "issuer")
        if not iss:
            say("iss", "the `iss` claim is never checked")
        elif any(not v or any(k != "str" or s not in ISSUERS for k, s in v) for _, v in iss):
            say("iss", "`iss` must be compared only with the fixed text https://accounts.google.com or accounts.google.com", iss[0][0])
        aud = value({"aud", "audience"}, "audience")
        if not aud:
            say("aud", "the `aud` claim is never checked")
        elif not all(v and v <= client for _, v in aud):
            say("aud", "`aud` must be compared only with the client_id the exchange sends", aud[0][0])
        nonces = [c for c in comparisons(flat, {"nonce"}) if not LITERAL.match(c[1])]
        if not nonces:
            say("nonce", "the `nonce` claim is never compared with the one in the cookie")
        exp = expiry_checks(flat)
        skew = [9999 if s is None else s for _, s in exp]
        if "exp" in library:
            exp.append((library["exp"][0], 0))
            if "clockTolerance" in library:
                v = flat.trace(*library["clockTolerance"][1])
                skew += [n if k == "num" else int((re.fullmatch(r"\s*(\d+)\s*s(?:ec\w*)?", str(n)) or [0, 9999])[1]) for k, n in v] or [9999]
        if not exp:
            say("exp", "the `exp` claim is never compared with the time")
        elif max(skew, default=0) > MAX_SKEW:
            say("exp", f"the tolerance of `exp` is above {MAX_SKEW} s, or cannot be read in the source", exp[0][0])
        thrown = {p for p, _ in library.values()}  # jwtVerify throws by itself
        for what, places in (("iss", iss), ("aud", aud), ("nonce", nonces), ("exp", exp)):
            if places:
                found.append(places[0][0])
                if not any(p[0] in thrown or flat.decides(p[0]) for p in places):
                    say(f"ignored-{what}", f"`{what}` is checked, but nothing is decided by the result", places[0][0])
                if places[0][0] < after:
                    say(f"order-{what}", f"`{what}` is checked before the code is exchanged: it is not the claim of the token Google answered with", places[0][0])
        return found

    # the address override, never in wrangler and local only
    def override(self):
        for f in self.wranglers:
            if re.search(r"\b" + OVERRIDE + r"\b", self.code(os.path.join(self.root, f))):
                self.add(f"override-wrangler:{f}", f, f"{OVERRIDE} is set in the wrangler config: it would point production's login elsewhere (it is for tests only)")
        for f in self.src.files:
            x = next((x for x in OTHER_OVERRIDE.finditer(self.src.mask(f)) if x.group(1) != OVERRIDE and not OWN_ADDRESS.search(x.group(1))), None)
            if x:
                self.add(f"override-name:{f}", f"{f}:{self.line(f, x.start())}",
                         f"an address of Google comes from the variable {x.group(1)}: only {OVERRIDE} may replace it, and only with a local address")
        read = re.compile(r"(?:\.|\[\s*[\"'])\s*" + OVERRIDE + r"\b|\{[^{}\n]*\b" + OVERRIDE + r"\b[^{}\n]*\}\s*=")
        for r in self.cfg["routes"]:
            if r.get("kind") in KINDS:
                for flat in self.flat(r):
                    x = read.search(flat.text)
                    if x and not self.local_guard(flat.text):
                        self.add(f"override-guard:{r['route']}", flat.where(x.start()),
                                 f"{OVERRIDE} is accepted without a check that it is http://127.0.0.1 or http://localhost")

    def line(self, f, pos):
        return self.src.text(f).count("\n", 0, pos) + 1

    # 5. no token is stored or logged; none comes from the browser
    def tokens(self):
        for p in self.srcs:
            f = os.path.relpath(p, self.root)
            text = self.code(p)
            x = TOKEN_COLUMN.search(text)
            if x:
                self.add(f"token-stored:{f}", f"{f}:{text.count(chr(10), 0, x.start()) + 1}",
                         "a Google token is written to the database: access, refresh and id tokens are never stored")
            x = BROWSER_TOKEN.search(text)
            if x:
                self.add(f"browser-token:{f}", f"{f}:{text.count(chr(10), 0, x.start()) + 1}",
                         "an id_token that comes through the browser (Google button, One Tap) is refused: only the token endpoint's answer counts")
        flats = [flat for r in self.cfg["routes"] if r.get("kind") in KINDS for flat in self.flat(r)]
        # Another integration's token is not Google's: only the files of this sign-in.
        mine = {f for flat in flats for _, f, _ in flat.marks}
        mine |= {f for f in self.src.files if GOOGLE_FILE.search(self.src.text(f))}
        for f in (f for f in self.src.files if f in mine):
            m, text = self.src.mask(f), self.src.text(f)
            # Other names for a token, and the names of the whole answer.
            holders = {(x.group(1), self.owner(f, x.group(1), x.start()))
                       for x in re.finditer(r"(?<![\w$.])([\w$]+)\s*[?!]?\.\s*" + TOKENS + r"\b", m, re.I)}
            alias = {(x.group(1), self.owner(f, x.group(1), x.end())) for x in re.finditer(r"\b(?:const|let|var)\s+([\w$]+)\s*(?::[^=;]*)?=\s*[\w$.?!]+\.\s*" + TOKENS + r"\s*[;\n]", m, re.I)}
            alias |= {(x.group(1), self.owner(f, x.group(1), x.end())) for x in re.finditer(r"\b" + TOKENS + r"\s*:\s*([\w$]+)\s*(?=[,}][^;]*\}?\s*=)", m, re.I)}
            for x in SINK.finditer(m):
                q = match(m, x.end() - 1)
                args = m[x.end():q]
                bad = TOKEN.search(args) or any(re.search(r"(?<![\w$.])" + re.escape(h) + r"(?![\w$])(?!\s*[?!]?\.)", args) and o == self.owner(f, h, x.start()) for h, o in holders) \
                    or any(re.search(r"(?<![\w$.])" + re.escape(h) + r"(?![\w$])", args) and o == self.owner(f, h, x.start()) for h, o in alias)
                if bad:
                    self.reported.add(f"A8:token-kept:{f}")
                    self.add(f"token-kept:{f}", f"{f}:{self.line(f, x.start())}",
                             "a Google token (or the whole answer of the token endpoint) goes to a store, a cookie or a log: use the claims and drop it")
                    break
        for flat in flats:
            self.renamed(flat)

    def renamed(self, flat):
        """A token handed to a function that calls it by another name."""
        m, names = flat.mask, set()
        for x in re.finditer(r"\b(?:let|const|var)\s+([\w$]+)\s*=\s*\(?\s*(?:(?:[\w$]+\s*[?!]?\.\s*)+" + TOKENS
                             + r"|([\w$]+))\s*(?=[);\n])", m, re.I):
            name, source = x.group(1), x.group(2)
            if source and not (source in names or TOKEN.fullmatch(source)):
                continue
            names.add(name)
            s = flat._owner(x.start())
            for y in SINK.finditer(m, x.end(), s.close):
                args = m[y.end():match(m, y.end() - 1)]
                if re.search(r"(?<![\w$.])" + re.escape(name) + r"(?![\w$])(?!\s*(?:[?!]?\.|:))", args):
                    where = flat.where(y.start())
                    file = where.rsplit(":", 1)[0]
                    if f"A8:token-kept:{file}" in self.reported:
                        return
                    self.reported.add(f"A8:token-kept:{file}")
                    self.add(f"token-kept:{file}", where,
                             f"a Google token, here called `{name}`, goes to a store, a cookie or a log: use the claims and drop it")
                    return

    def owner(self, f, name, pos):
        """Which variable a name is at a position: the same name in another function is another one."""
        d = self.src.lookup(f, name, pos)
        if d:
            return d.file, d.start
        m = self.src.mask(f)  # a parameter: the outermost block around the position
        i, top = pos, None
        while i > 0:
            i -= 1
            if m[i] in CLOSERS:
                i = match_back(m, i)
            elif m[i] == "{":
                top = i
        return f, top

    # 8. the event and the platform's own request log
    def logs(self):
        for r in self.cfg["routes"]:
            if r.get("kind") in KINDS and not r.get("log_in_helper"):
                for flat in self.flat(r):
                    if "login_attempt" in flat.text and not re.search(r"[\"'`]" + METHOD + r"[\"'`]", flat.text):
                        self.add(f"event:{r['route']}", flat.where(flat.text.index("login_attempt")),
                                 f"the login_attempt event must carry auth_method: \"{METHOD}\"")
        for f in self.src.files:
            m = self.src.mask(f)
            x = next((x for x in LOGS_ADDRESS.finditer(m) if re.search(r"\.\s*(?:url|href|search)\b|\.\s*query\s*\(", m[x.end():match(m, x.end() - 1)])), None)
            if x or any(spec == "hono/logger" for spec, _ in self.src.imports(f)[1]):
                self.add(f"log-address:{f}", f"{f}:{self.line(f, x.start()) if x else 1}",
                         "the address of requests goes to the log (hono/logger does it too): the callback's holds the code and the state")
        for f, c in self.conf.items():
            if any(k.endswith("observability.traces.enabled") and v is True for k, v in (c or {}).items()):
                self.add(f"traces:{f}", f, "observability.traces records the full address of each request, with the code and the state of the callback: leave it off")
            if c is None:
                self.add(f"wrangler:{f}", f, "the wrangler config could not be read")
                continue
            places = {k[:-len("observability.logs.invocation_logs")]: v for k, v in c.items() if k.endswith("observability.logs.invocation_logs")}
            # An environment with an observability block of its own does not inherit the other.
            blocks = {k[:k.index("observability")] for k in c if re.match(r"(?:env\.[\w-]+\.)?observability\.", k)}
            if places.get("") is not False or any(places.get(b) is not False for b in blocks):
                self.add(f"invocation-logs:{f}", f,
                         "observability.logs.invocation_logs must be false (also in each environment with its own observability): "
                         "the default request log may keep the callback's address, with the code and the state")
        if not self.conf:
            self.add("invocation-logs", "wrangler", "no wrangler config found: observability.logs.invocation_logs must be false")

    # 9. the fake login of previews and tests
    def entries(self, live=True):
        """The entry files of production (or of the rest), one per config and environment."""
        out = []
        for f, c in self.conf.items():
            base = os.path.dirname(f)
            for k, v in (c or {}).items():
                e = re.fullmatch(r"(?:env\.([\w-]+)\.)?main", k)
                if e and isinstance(v, str) and live != bool(NOT_PRODUCTION.search(e.group(1) or os.path.basename(f))):
                    out.append(os.path.normpath(os.path.join(base, v)))
        return sorted(set(out))

    def bundle(self, entries):
        """The repository's files an entry brings in, and the imports not understood."""
        todo, seen, lost = list(entries), {}, []
        while todo:
            f = todo.pop()
            if f in seen or not os.path.isfile(os.path.join(self.root, f)):
                continue
            seen[f] = True
            for spec, target in self.src.imports(f)[1]:
                if target:
                    todo.append(target)
                else:
                    lost.append((f, spec))
        return list(seen), lost

    def fake(self):
        fake = self.cfg["fake_login"]
        entries = self.entries()
        shipped, lost = self.bundle(entries)
        if not shipped:
            self.add("entry", "wrangler", "the production entry (`main`) was not found in the wrangler config: nothing shows what production ships")
        for f in shipped:
            x = FAKE.search(self.src.text(f))
            if x and not (fake and f == os.path.normpath(fake["file"])):
                self.add(f"fake-in-production:{f}", f"{f}:{self.line(f, x.start())}",
                         f"`{x.group(0)}` in a file that production ships: a fake login lives in an entry file of its own, never behind an `if` or a variable")
            elif fake and (fake["marker"] in self.src.text(f) or re.search(r"[\"'`]" + re.escape(fake["route"]) + r"[\"'`]", self.src.text(f))
                           or any(g == f for g, _, _ in self.routes.find(fake["route"]))):
                self.add(f"fake-in-production:{f}", f, "a file that production ships holds the marker or the route of the fake login")
        if fake is False:
            # Nothing declared: nothing that looks like one, by name anywhere or by what only previews run.
            only = [f for f in self.bundle(self.entries(live=False))[0] if f not in shipped]
            for f in sorted(set(self.src.files) | set(only)):
                x = f not in shipped and (FAKE.search(self.src.text(f)) or (f in only and re.search(r"cookie|session", self.src.text(f), re.I)))
                if x:
                    self.add(f"fake-undeclared:{f}", f"{f}:{self.line(f, x.start())}",
                             f"fake_login is false, but `{x.group(0)}` here looks like a sign-in for previews or tests: declare it")
            return
        path = os.path.normpath(fake["file"])
        if not os.path.isfile(os.path.join(self.root, path)):
            self.add("fake-file", ".quality/auth.json", "fake_login.file does not exist")
            return
        stem = re.sub(r"\.[cm]?[jt]sx?$", "", os.path.basename(path))
        if path in shipped or any(s.rstrip("/").split("/")[-1].split(".")[0] == stem for _, s in lost):
            self.add("fake-shipped", path, "the production entry imports the fake login: it must live in a separate entry file")
        text = self.src.text(path)
        if fake["marker"] not in text:
            self.add("fake-marker", path, "fake_login.marker is not in the file of the fake login: CI would look for nothing")
        if not any(COMPARES.search(text[max(0, x.start() - 80):x.end() + 80]) for x in HOST_CHECK.finditer(self.src.mask(path))):
            self.add("fake-host", path, "the fake login does not check the host: it must refuse any host outside the previews and localhost")
        proofs = self.pipeline()
        if not any(fake["marker"] in t for t in proofs):
            self.add("fake-ci", ".github/workflows", "no CI step looks for fake_login.marker in the production bundle")
        if not any(fake["route"] in t and re.search(r"\b404\b", t) for t in proofs):
            self.add("fake-live", ".github/workflows", "no step after the deploy checks that fake_login.route answers 404 in production")

    def pipeline(self):
        """The workflows, and the scripts they (or package.json) call by name."""
        out, folder = [], os.path.join(self.root, ".github", "workflows")
        names = sorted(os.listdir(folder)) if os.path.isdir(folder) else []
        for fn in names:
            if fn.endswith((".yml", ".yaml")):
                out.append(re.sub(r"(?m)^\s*#.*$|\s#\s.*$", "", self._raw(os.path.join(folder, fn))))
        called = "\n".join(out)
        scripts = []
        for dp, dns, fns in os.walk(self.root):
            dns[:] = [d for d in dns if d not in ("node_modules", ".git", "dist", "build", ".wrangler")]
            if "package.json" in fns:
                try:
                    found = json.loads(self._raw(os.path.join(dp, "package.json"))).get("scripts")
                except (ValueError, AttributeError):
                    continue
                scripts += [(k, v) for k, v in (found or {}).items() if isinstance(v, str)]
        names = {name for name, _ in scripts}
        ran, more = set(), True
        while more:
            more = False
            for i, (name, command) in enumerate(scripts):
                # `pretest` runs with `test`; `preview` is a name of its own.
                base = re.sub(r"^(?:pre|post)", "", name)
                if i not in ran and any(self.asked(n, called) for n in {name, base if base in names else name}):
                    ran.add(i)
                    called += "\n" + command
                    more = True
        done = set()
        for x in re.finditer(r"[\w./-]+\.(?:sh|py|[cm]?[jt]s)\b", called):
            rel = os.path.normpath(x.group(0))
            p = os.path.join(self.root, rel)
            if rel not in done and not rel.startswith("..") and os.path.isfile(p):
                done.add(rel)
                text = self._raw(p) if p.endswith((".sh", ".py")) else self.code(p)
                out.append(re.sub(r"(?m)^\s*#.*$", "", text) if p.endswith((".sh", ".py")) else text)
        return out

    @staticmethod
    def asked(name, called):
        """Whether a command of `called` runs the script of package.json."""
        word = r"(?<![\w:-])" + re.escape(name) + r"(?![\w:-])"
        flags = r"(?:\s+--?[\w-]+(?:[= ](?!run\b)[\w./@-]+)?)*\s+"
        # npm needs `run`, but for test and start; the others take the name alone.
        runners = [r"\b(?:npm|pnpm|yarn|bun)" + flags + r"run(?:-script)?" + flags,
                   r"\b(?:pnpm|yarn)" + flags, r"\b(?:run-s|run-p|npm-run-all|turbo)\b[^\n;&|]*?"]
        if any(re.search(r + word, called) for r in runners):
            return True
        return name in ("test", "start") and bool(re.search(r"\bnpm\s+(?:%s\b)" % ("test|t" if name == "test" else "start"), called))

    @staticmethod
    def _raw(p):
        try:
            return open(p, encoding="utf-8", errors="replace").read()
        except OSError:
            return ""
