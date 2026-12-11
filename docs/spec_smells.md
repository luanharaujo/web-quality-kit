# Spec: code smells check (`smells`, kit 1.38.0)

Black-box description. Two rules over TypeScript/JavaScript source, a CLI that lists cases, and a never-worse gate in the web health panel.

## Interface

### CLI: `node tools/smells.mjs <root> <path>...`
- `<root>`: directory the reported file names are relative to. `<path>`: a file or a folder (read recursively), relative to `<root>` or absolute.
- Read: `.js .jsx .ts .tsx .mjs .cjs .mts .cts`. Skipped: `node_modules .git .wrangler dist build coverage`, files named `*.test.*` or `*.spec.*`, `*.d.ts`. A file passed by name is always read when its extension matches (even a test file).
- stdout: one JSON array, sorted by file then line, each case `{"file": <relative path>, "line": <1-based>, "rule": "swallowed-error" | "mixed-clock", "text": <the source line, trimmed, up to 160 chars>, "detail": <short English reason>}`. No case: `[]`.
- Exit 0 on success (cases do not change it). A path that does not exist: exit 2, message on stderr, nothing on stdout.

### web-ci action inputs (and the env of `scripts/web_ci.sh`)
- `smells`: `""` (default, off), `"warn"` or `"gate"` (`SMELLS`). Anything else: the step fails with an error message.
- `smells-paths`: folders or files, space separated (`SMELLS_PATHS`); empty = the value of `lint-paths` (`LINT_PATHS`). If both are empty while `smells` is on: the step fails with an error.

### Panel (`scripts/web_health.py`)
`collect --smells <cases.json> --smells-mode warn|gate` (default `warn`) stores two case lists, `swallowed_error` and `mixed_clock`. `compare` shows two rows:
- `Error thrown away around a write` and `performance.now() mixed with Date.now()` (translated with `--lang pt` from `scripts/panel_pt.json`); columns: count (with `(N new)` when there are new cases), limit `none new` in gate mode and `warning only` in warn mode, change against main.
- Details list the cases (`file:line`, rule, text and reason).

## Rule 1: `swallowed-error`

A failure is thrown away when nothing is done with it. A case is reported on the line of the `catch` clause, or of the `.catch` name for a chained one.

**Write** = any of: a call `.run()`, `.batch(...)` or `.exec(...)` whose receiver text mentions a database (`db`, `DB`, `...Db`, `prepare(`, `.bind(`, `sql`, `storage`, `database`, `d1`); a call `.put(...)` or `.delete(...)` whose receiver text mentions `env`, `storage`, `bucket`, `kv`, `r2`, `namespace` or `cache(s)`; a `fetch(...)` (also `x.fetch(...)`) whose options object has `method` set to the string POST, PUT, PATCH or DELETE (any case), or `fetch(new Request(url, {method: ...}))`.

**Flagged**
1. `try { ...a write... } catch {}` or `catch (e) {}`, where the catch body is empty (comments only count as empty) or only `return`, `return null`, `return undefined`.
2. `<expr>.catch(cb)` where `cb` is an arrow or function expression that is empty or returns only `null`, `undefined`, `void 0`, `{}`, `[]`, `false` or `""` (block or expression body), and `<expr>` contains a write, or a database read (a chain with `prepare(` ending in `.first()`, `.all()` or `.raw()`), or is any other call or promise, except the exemptions below.

**Not flagged**
- A catch body or callback that does anything else: a log, a rethrow, returning a value, a statement.
- An empty `catch` whose try block holds no write (e.g. `JSON.parse`, a regex `exec`).
- `.catch(silent)` on a call ending in `.json()`, `.text()`, `.arrayBuffer()`, `.blob()`, `.formData()`, `.clone()`, `.cancel()`, `.close()`; on `import(...)`; on a `fetch` that is not a write method.
- A marked swallow: a comment `tolerant-read: <reason>` (a non-empty reason on the same line after the colon) found from the line before the statement to the last line of the catch clause or of the `.catch(...)` call. A bare `tolerant-read:` does not count. The line before counts only when it holds nothing but a comment (a trailing comment belongs to the code it follows). For a `try`, the marker may sit before the `try`, on the `catch` line or inside the catch block. One marker covers one statement: inside an object literal it covers its own property, never the others, and an array element or arrow body is its own unit.

## Rule 2: `mixed-clock`

`performance.now()` (also `window.`, `self.`, `globalThis.` prefixed) is the monotonic clock; `Date.now()` and `new Date()` with no argument are the wall clock. A case is a subtraction, sum, product, division or comparison (`< <= > >= == === != !==`) with the monotonic clock on one side and the wall clock on the other. A side's clock comes from the expression itself, from parentheses, from `.getTime()`/`.valueOf()`, `Number()`, `Math.round/floor/ceil/trunc/abs/max/min`, from nested arithmetic, and from local variables (`const`, `let` and plain assignments in the same function or file scope) initialised or assigned from such expressions. Reported on the line of the expression, once per mixing expression (not again for each expression around it).

A subtraction of two readings of the same clock is a duration and carries no clock (so `Date.now() - (performance.now() - p0)` with `p0` from `performance.now()`, and the difference of two durations, are not mixes). A function parameter, or a variable declared without a value, starts with no clock even if an outer variable has the same name.

**Not flagged**: each clock used alone or only with its own kind, in one function or many; `new Date(isoString)` or any `new Date(arg)` (takes the clock of its argument, normally none); any expression containing `performance.timeOrigin` (the legitimate conversion); the two clocks both present in a function but never in the same expression or variable chain.

## Never worse than main
- A case is identified by `(file, rule, text)`; its line number does not matter, so code that moved is the same case. Equal cases are counted (a second identical line is new).
- Mode `gate`: against the run on main, a case beyond those main had fails the health check (🔴, exit 1; `--no-fail` still gives exit 0); the cases main already had only warn (🟡). A case removed is fine. The first run (no numbers from main) never fails; a main run made without `smells` (no such metric) does not fail either.
- Mode `warn`: the rows are shown, never red, never fail.
- Zero cases: 🟢 row.
