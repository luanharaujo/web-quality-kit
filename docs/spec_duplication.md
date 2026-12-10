# Spec: duplicated code check (`duplication`), kit 1.33.0

Expected behavior and public interface of the duplication check.

## Purpose

Show how much of a repository's code is copied, and which helper functions were copied under the same name instead of shared. Warn by default; on request, fail a pull request that makes it worse than the default branch ("never worse than main").

## Public interface

### Script `scripts/duplication.py`

`python3 scripts/duplication.py check --root DIR [options]` prints one JSON object on stdout.

| Option | Default | Meaning |
|---|---|---|
| `--root` | `.` | Repository root. All paths in the result are relative to it, with `/`. |
| `--paths` | `.` | Folders or files to measure, space separated, relative to the root. A path that does not exist is an error. |
| `--ignore` | empty | Extra globs to leave out, space separated. A glob without `/` matches a name in any folder (`*.gen.ts`); `**` crosses folders (`src/generated/**`). |
| `--tests` | off | Measure tests and fixtures too. |
| `--mode` | `warn` | `warn` or `gate`. Anything else is an error. Recorded in the result; the script itself never fails because of the numbers. |
| `--tolerance` | `0.5` | Percentage points; recorded in the result for the comparison. |
| `--min-lines` | `8` | Smallest block (lines) that counts as a clone. |
| `--min-tokens` | `70` | Smallest block (tokens) that counts as a clone. |
| `--helper-files` | `3` | A helper name declared in at least this many files is listed. |
| `--jscpd` | the kit's pinned binary under `tools/node_modules/.bin/jscpd` | The clone detector. |

Exit code: 0 when it measured; 1 when it could not (bad mode, missing path, detector failure). The JSON is printed in both cases and then has a non-empty `errors` list.

Result fields: `mode`, `tolerance`, `errors` (list of texts), `percentage` (share of duplicated lines, 0 to 100, two decimals), `lines`, `duplicated_lines`, `clones` (count), `clone_list` (each: `a`, `b` the two files in alphabetical order, `a_line`, `b_line` first lines, `lines`, `hash` identifying the pair of blocks, the same wherever the files are and whichever is reported first), `helpers` (each: `name`, `lang` `js`|`py`|`swift`, `files` sorted), `files` (how many files were measured).

### Which files are measured

Code files by extension: `.js .mjs .cjs .jsx .ts .mts .cts .tsx .py .swift .vue .svelte .astro`. In a git repository the files git knows or would add (so `.gitignore` is respected); otherwise a folder walk. Always left out: `node_modules`, `dist`, `build`, `out`, `.git`, `coverage`, `vendor`, caches and virtual environments, `*.min.*`, `*.d.ts`, `*.generated.*`, `*.gen.*`. Left out unless `--tests`: folders `test`, `tests`, `__tests__`, `e2e`, `spec`, `fixtures`, `__fixtures__`, `__mocks__`, files `*.test.*`, `*.spec.*`, `test_*.py`, `*_test.py`, `conftest.py`, Swift `*Tests.swift`, `*Test.swift`, `*Tests/**`. A repository's own `.jscpd.json` has no effect.

### Helper names

A helper is a function declared at the top level of a module (the line has no indentation): in JavaScript and TypeScript `function f`, `async function f`, `export function f`, `export default function f`, and `const|let|var f = ... =>` or `= function` (with or without `export`, `async`, a type annotation); in Python `def f` and `async def f`; in Swift `func f` (any access modifier). Nested functions, class methods and Swift members are not helpers. Names are counted per language. Not counted: names shorter than 3 characters, names starting with `test`, Python dunder names, and the entry-point names `main handler default fetch scheduled queue setup teardown init get post put patch delete head options`. A file declaring the name twice counts once. Listed when declared in `--helper-files` or more files.

### Action `actions/web-ci` inputs

| Input | Default | Meaning |
|---|---|---|
| `duplication` | `warn` | `off` (nothing measured, no row), `warn`, `gate`. Any other value fails the step with an error naming the allowed values. |
| `duplication-paths` | empty | Folders to measure; empty = `lint-paths`; if that is empty too, the whole repository. |
| `duplication-ignore` | empty | Extra globs (see `--ignore`). |
| `duplication-tests` | `false` | `true` = also measure tests and fixtures. |
| `duplication-tolerance` | `0.5` | Percentage points of growth allowed against main in `gate`. |
| `duplication-min-lines` | `8` | Smallest clone, in lines. |

`scripts/web_ci.sh` takes the same settings as environment variables `DUPLICATION`, `DUPLICATION_PATHS`, `DUPLICATION_IGNORE`, `DUPLICATION_TESTS`, `DUPLICATION_TOLERANCE`, `DUPLICATION_MIN_LINES` and saves the result in `health.json` under `metrics.duplication` (absent when `off`). `web_health.py collect --duplication FILE` reads a result file into the same place.

## Verdict (`web_health.py compare BASE HEAD`)

`BASE` is main's `health.json` or `-` (nothing from main). The panel gets two rows.

1. **Code duplication (jscpd)**: bar, the share of duplicated lines and the clone count, `(N new)` when there are new clones, the limit column (`warn`: "warning only"; `gate`: main plus the tolerance, no new clone), and an arrow against main (lower is better; `=` when equal; `—` when there is nothing to compare). Yellow when there is any clone, green when none. Below the table, a collapsible list of the new clones (or, with none, up to 15 existing ones), each with both files and lines.
2. **Helper names declared in 3+ files (warning only)**: the count, `(N new)` when some helper is new, a collapsible list with each name, its file count and files. A helper main did not list, or a file main's list did not have for that name, is marked `(new)`. Never red.

Rules:

- **`warn` never fails** and never shows red for the numbers, whatever the growth.
- **`gate` fails** (exit 1, row red, `::error::` naming "Code duplication (jscpd)") when main's numbers exist and either the share is higher than main's by more than the tolerance (a note says so), or the PR has a new clone. Equal or lower never fails.
- **A clone is old** when main had a clone with the same pair of blocks (same content, even if the files moved or were renamed) or a clone between the same two files. Each old clone is used once: a second copy of a block main had is new.
- **First measure** (`BASE` is `-`) or a main without duplication numbers (the PR that turns the check on): nothing to compare, never fails; the panel says "baseline".
- `--no-fail` turns the gate verdict into a report (exit 0), as for the other checks.
- **Could not measure** (`errors` not empty): a configuration row; yellow in `warn` (exit 0), red in `gate` and failing even with `--no-fail`, the error line naming "Duplication".
- **Dropped input**: main's numbers were `gate` and the PR has no duplication numbers: red row "not measured in this PR", fails. Main's were `warn` and the PR has none: no failure, no row.
- `--lang pt` shows the panel texts in Portuguese. The PR comment (`pr-description`) explains both rows, as "warns".

## Cases and boundaries

- Different code in several files: 0 clones, 0%.
- The same block in two files (names inside it may differ): 1 clone between them; three copies are reported as the clones jscpd finds between them (at least 2).
- Blocks shorter than `--min-lines`: not clones.
- A name in 2 files, or nested, or in a method: not listed; in 3 files: listed; `--helper-files 4` lists only names in 4+.
- A helper `resp` in a `.py` file and in two `.ts` files: two languages, not listed together.
- Only `duplication-paths` folders are measured; a path that does not exist is an error, not "0%".
- Not covered by this spec: how jscpd tokenizes, the exact bar scale.
