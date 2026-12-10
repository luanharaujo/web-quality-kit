# Spec: incremental mutation testing (`actions/mutation`, kit 1.39.0)

The tool is StrykerJS, pinned by the kit; a repository never installs it.

## Purpose

Show whether the tests of the files a pull request changes would notice a bug in them. The kit changes the code in small ways ("mutants"), runs the app's test command for each, and reports which changes no test noticed ("survivors"). Report only: it never turns a pull request red.

## Interface

### Action `actions/mutation`

Inputs (all strings):

| Input | Default | Rules |
|---|---|---|
| `mode` | required | `changed` or `full`. Anything else: the action fails with an error naming the value. `changed` outside a `pull_request` event: fails with an error. |
| `mutation-paths` | required | Globs, comma or newline separated, relative to `working-directory`. Empty or only separators: fails with an error. |
| `test-command` | required | Shell command, run from `working-directory`; exit 0 = tests pass, non-zero = a mutant is caught. |
| `working-directory` | `.` | Project folder relative to the repository root. |
| `budget-minutes` | `10` | Positive number (decimals allowed). Not a number: fails with an error. |
| `max-survivors` | `20` | Rows of the survivors table. |
| `full-workflow` | `Mutation` | Name of the workflow whose last successful run on the default branch saved the artifact `mutation`. |
| `lang` | `en` | `en` or `pt`. |

Modes:
- `changed`: mutates only files changed by the pull request (not deleted) that match `mutation-paths`.
  It saves the full Stryker report as artifact `mutation-pr` (7 days).
- `full`: mutates every file under `working-directory` that matches `mutation-paths`. Saves the artifact `mutation` (`mutation.json`, `report.json`, 90 days). If main's saved numbers are for the very same commit, nothing is re-run and the numbers are kept.

Outcome: the step summary gets the panel. The action never fails because of the score, the survivors, the time budget or because the tool could not run. It fails only on invalid inputs or when the kit's tools cannot be installed.

### Script `scripts/mutation.py`

- `scope --globs G [--root DIR] [--changed LIST] [--prefix DIR]`: prints one path per line, relative to `--root`, sorted. `--changed` is a file of repository-relative paths; `--prefix` is the project folder inside the repository (paths outside it are ignored). Exit 0 even when nothing matches (empty output).
- `run --files LIST --test-command CMD --out DIR --stryker BIN [--budget-minutes N] [--cwd DIR]`: writes `DIR/report.json` (Stryker mutation-testing-elements JSON) and returns exit 0 on success, 124 when the time budget ran out, another non-zero code when Stryker could not run. After it returns, no `.stryker-tmp` is left in `--cwd` and the project sources are unchanged. On timeout no test process of the run is left running and no report is written.
- `summarize REPORT --scope changed|full --commit SHA --tool NAME`: prints JSON with `scope`, `commit`, `tool`, `score` (null when there are no countable mutants), `detected`, `undetected`, `counts` (per status), `files` (per file `detected`/`undetected`) and `survivors` (sorted by file, line, mutator; each with `file`, `line`, `mutator`, `change`, `status`).
- `panel [HEAD.json] [--state ok|none|same|budget|failed|empty] [--base MAIN.json] [--max-survivors N] [--rc N] [--budget-minutes N] [--lang en|pt]`: prints the Markdown panel; exit 0 always (except bad usage: `ok` without HEAD).

## Which files are mutated

A file is mutated when: it matches at least one glob, its extension is JavaScript or TypeScript (`.js .jsx .mjs .cjs .ts .tsx .mts .cts`), it is not a test or declaration file (`*.test.*`, `*.spec.*`, `*_test.*`, `*_spec.*`, `*.d.ts`), it is not under `node_modules`, `.git`, `dist`, `build`, `coverage`, and (in `changed` mode) the pull request changed it and it still exists.

Glob syntax: `*` matches any characters except `/`; `**/` matches zero or more folders; `**` matches anything including `/`; `?` one character except `/`. Whitespace around commas is ignored. Leading `./` prefixes (any number) are ignored; a hidden folder such as `.hidden/*.js` is matched like any other. File names are literal: a file like `src/[id].ts` is matched by its own name and is really mutated (its characters `[ ] { } ( ) * ? + @` are never read as glob syntax).

## Score

`detected` = mutants Killed or Timeout; `undetected` = Survived or NoCoverage; `score` = detected / (detected + undetected) as a percentage. Compile and runtime errors count on neither side. A file with no countable mutants has no score ("no mutants").

## Panel

Title `## Mutation testing (do the tests catch real mistakes?)` (Portuguese titles and texts: `scripts/panel_pt.json`).

State `ok`:
1. A line saying it is report only, with the tool name and version and the name of the artifact that holds the full report (`mutation-pr` in `changed` mode, `mutation` in `full` mode).
2. A table `| | Item | Now | Limit | vs main |`: first a total row ("Files of this PR" in `changed`, "All mutated files" in `full`), then one row per file with countable mutants, sorted by name. Each row: a dot, a 10-cell bar (`▓` filled, `░` empty), the score with one decimal and `(detected of total)`, the text "warning only", and the comparison.
3. Dot: 🟢 when the score is at least 80% and not worse than main's; 🟡 otherwise (including no mutants). Never 🔴, in any state.
4. Comparison (`vs main`): `↑ +X` / `↓ −X` (percentage points, one decimal) when main's numbers contain that file (for the total row: only when main's files with countable mutants are exactly the same set as this run's; with a different set the total row shows `new`, never an arrow or `=`), `=` when equal to one decimal, `new` when there is no number from main for it. Main's numbers are used only if they were produced with the same tool name and version; otherwise no arrow anywhere and a sentence saying the tool or its settings changed. With no main numbers at all, a sentence saying there are none yet. With usable main numbers, a line with main's overall score and short commit.
5. If there are survivors: a collapsible list `Survivors (N)`: a table of `file:line`, mutator name and the replacement code, sorted by file and line, cut at `--max-survivors` rows plus one row saying how many more are in the full report. `|` inside code is escaped.

Other states, each a title and one sentence, no table: `none` (no changed file matches; green), `same` (main unchanged since the last full run; numbers kept), `budget` (did not finish within N min, no score), `failed` (the tool did not run, with the exit code), `empty` (the tool finished but its report is empty or invalid). `lang pt` translates all of it, with a decimal comma in numbers.

## Failure and boundary cases

- No changed file matches: one short panel, the tool is not installed or run, job green.
- Time budget runs out: run stopped within seconds of the budget, no score, panel says so, job green.
- Tests already fail without any mutation: Stryker refuses to start; panel says the tool did not run; job green.
- A survivor in a file never lowers the job's result; a better or worse score than main only changes the arrow and the dot.
- Stryker's own per-mutant time limit is at least 30 s (the kit's CI rule).
- The sources of the project are never modified in place (the run happens in a throwaway copy).

## Not covered

TypeScript type checking of mutants (off), per-test coverage (all mutants run the whole command), a score limit (none set), Swift or Python (other kits).
