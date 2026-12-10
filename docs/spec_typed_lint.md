# Spec: type-aware promise lint (kit 1.32.0)

## What it is
The kit's ESLint config (`tools/eslint.config.mjs`, used by `actions/web-ci` input `lint-paths` and by `scripts/web_ci.sh`) also runs three type-aware rules from typescript-eslint, as errors:

| Rule | Catches |
|---|---|
| `@typescript-eslint/no-floating-promises` | a promise that is not awaited, returned, `.catch`-ed, `.then`-ed with a rejection handler, or marked with `void` |
| `@typescript-eslint/no-misused-promises` | an async function where a `void` callback is expected (event handlers, `forEach`) or a promise in a condition |
| `@typescript-eslint/await-thenable` | `await` of a value that is not a promise |

## Interface
- No new input. The rules run wherever the lint already runs. The config is used like before: `KIT_LINT_ROOT=<repo root> eslint --config tools/eslint.config.mjs ...` (root defaults to the current directory).
- Output is the normal ESLint output; cases enter the health JSON as metric `eslint` with those rule ids and `level: "error"`.
- Warnings are written to stderr as `::warning::...`; stdout (the JSON) is untouched.

## Which files are typed
- Typed files are the `.ts`/`.tsx` (also `.mts`/`.cts`) files that the repository's `tsconfig.json` at the root includes, plus those of the projects it lists in `references` (solution-style root, followed recursively). Files in `node_modules` are never typed.
- Plain `.js`, `.mjs`, `.jsx`, and every `.ts`/`.tsx` not covered keep the previous untyped rules only.

## Cases and boundaries
- No `tsconfig.json` at the root: typed rules are off; stderr has `::warning::Typed lint skipped: no tsconfig.json at the repository root ...`. Lint exit code is not affected by this.
- Some `.ts`/`.tsx` files (not `.d.ts`, not under `node_modules`, `dist`, `vendor`, `.wrangler`, `.git`) outside the tsconfig: stderr has `::warning::Typed lint skipped for N .ts/.tsx file(s) not covered by a tsconfig`; those files are linted untyped, with no error from the parser.
- Empty tsconfig (`{}`): behaves as TypeScript does, every `.ts`/`.tsx` under its folder is covered and typed.
- Root reached through a symlink (for example a macOS temp dir): paths are resolved with realpath, so the typed files still match; nothing is silently skipped.
- `.tsx`, `.mts` and `.cts` files covered by the tsconfig are typed like `.ts`.
- Unreadable or invalid tsconfig (bad syntax or bad option): `::warning::Typed lint skipped: invalid tsconfig (...)`; those files are linted without types, with no parser error and no case in the health JSON. ESLint exit code stays 0 or 1, never 2 because of this.
- A `references` entry that points to a missing project, and a tsconfig whose `extends` names a package that is not installed, are invalid tsconfigs: same warning, same fallback. The typed rules need the repository's dependencies installed only for that case (a tsconfig that extends a package).
- Paths with glob characters (`[ ] { } * ? ( ) !`, as in `src/[id].ts` or `app/[slug]/page.ts`) are typed like any other path.
- Caught: `save();` as a statement where `save` returns a promise; `el.addEventListener("click", async () => {...})` where a void callback is expected; `await 5`.
- Not caught: `await save()`, `void save()`, `save().catch(...)`, `return save()`, `await Promise.all([...])`, `() => { void save(); }`.
- Position of the case in a file does not matter for the comparison with main (a case is file + rule + the line text, as for the other lint rules).

## Comparison with main
The typed cases go through the same comparison as every ESLint case in `scripts/web_health.py`: in baseline mode a case already on main only counts, a new case fails the job; a case that only moved lines is not new; first run without a baseline does not fail. Warnings from this feature (skipped files) are never cases and never fail.

The numbers saved with the health record which lint rules and file kinds (`.mts`, `.cts`) the kit covered (`lint_scope`). A case whose rule did not run on main, or whose file kind was not linted on main (numbers taken by an older kit, which have no such record), counts as baseline: it warns and never fails, even if it is not on main's list. The record also holds the files that were typed and the files that were linted (`typed_files`, `linted_files`, written when `web_ci.sh` runs the lint). A promise case in a file that main linted but did not type (the repository added or widened its tsconfig, fixed a broken one, or added a reference) counts as baseline too; a case in a file main did not have at all is new and fails. Once main's numbers come from this kit version and cover the file, every case is compared as usual.

## Cost
The type-aware rules build a TypeScript program, so lint time grows with the size of the app; install and build are not needed, only the tsconfig and the sources.

## Fixture
`tests/cases/typed/`: `tsconfig.json` (includes `src`), `src/bad.ts` (one of each rule), `src/good.ts` (properly handled), `outside/loose.ts` (floating promise outside the tsconfig, must not be reported). Test: `python3 tests/test_typed_lint.py` (needs `npm ci` in `tools/`).
