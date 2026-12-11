#!/usr/bin/env bash
# Runs every check the caller turned on and writes their outputs to $OUT,
# then health.json. Same script in CI (actions/web-ci) and on a laptop.
# A check that finds problems does not stop the others: the verdict is
# web_health.py compare's job.
#
# Settings (environment, all optional; empty = check off):
#   LINT_PATHS      paths for ESLint, space separated
#   TSC_PROJECTS    one tsconfig directory per line (tsc --noEmit -p <dir>)
#   HTML_GLOBS      HTML files for html-validate, space separated globs
#   SITE_DIR        static site root for broken links and Lighthouse
#   LH_PATHS        pages for Lighthouse, space separated (e.g. "/ /treinos/")
#   SITE_MOUNT      serve SITE_DIR under this path (an app built with base /treinos/)
#   LINKS_SKIP_PATHS  site paths the broken-links check ignores (space separated, e.g.
#                   "/manifest.webmanifest"): files that live outside SITE_DIR on the
#                   real site, so this server cannot serve them. Exact path, any ?query
#   LH_CATEGORIES   Lighthouse categories shown, default all four (a noindex page: drop seo)
#   LH_RUNS         Lighthouse runs per page (median), default 3
#   BUDGET_MODE     "absolute" or "baseline" = performance budget on the Lighthouse
#                   pages (scripts/budget.py); needs LH_PATHS. Empty = off
#   BUDGET_FILE     the repository's web-budget.json (stricter limits, exceptions)
#   SITE_RULES      "absolute" or "baseline" = static rules on SITE_DIR (scripts/site_rules.py):
#                   cache headers, fonts, images. Empty = off
#   HEADERS_FILE    the published _headers file, default SITE_DIR/_headers
#   KNIP            "absolute" or "baseline" = unused files, exports and dependencies
#                   (knip, pinned in the kit's tools). Empty = off
#   DUPLICATION     "warn" (default) = share of duplicated lines and clones (jscpd, pinned in the
#                   kit's tools) and helper names declared in 3+ files, shown in the panel,
#                   never failing; "gate" = a PR that raises the share beyond DUPLICATION_TOLERANCE
#                   points or adds a clone fails; "off" = no check
#   DUPLICATION_PATHS      folders to measure, space separated (default: LINT_PATHS, else ".")
#   DUPLICATION_IGNORE     extra globs to leave out, space separated (node_modules, build output,
#                          tests and fixtures too unless DUPLICATION_TESTS is true)
#   DUPLICATION_TESTS      "true" = measure tests and fixtures too
#   DUPLICATION_TOLERANCE  percentage points the share may grow in gate mode (default 0.5)
#   DUPLICATION_MIN_LINES  smallest clone, in lines (default 8)
#   BUNDLE_DIR      folder whose .js/.css are summed; BUNDLE_MAX_KB its limit (gzip)
#   BUNDLE_PARTS    JSON with budgets per part (initial load, named chunks); when set, the
#                   total is shown but does not block and growth is checked per part
#   AUDIT_DIRS      folders with a package-lock.json for npm audit, space separated
#   TEST_COMMAND    shell command that runs the tests (output parsed for ok/FALHOU)
#   DATA_GUARD      "true" = look for personal data and secrets (public repositories)
#   SERVER_QUERIES  the repository's server-queries.json = database checks of the server
#                   (scripts/server_queries.py: N+1 with 3 vs 30 rows, list routes
#                   without that test, missing indexes) and the query-in-a-loop
#                   lint (warning only) on its "source" folders. Empty = off
#   SMELLS          "warn" or "gate" = code smells in TS/JS (tools/smells.mjs): an error
#                   thrown away around a write (empty catch, .catch(() => null)) and
#                   performance.now() mixed with Date.now(). "gate": only new cases
#                   (not on main) fail. Empty = off
#   SMELLS_PATHS    folders or files for it, space separated (default: LINT_PATHS)
#   AUTH_CONFIG     the repository's login declaration (default .quality/auth.json):
#                   login policy check (scripts/auth_check.py); always on, a login
#                   found without a declaration fails. "off" works only in the kit's
#                   own repository (anywhere else it is a failure)
#   AUTH_DYNAMIC    "false" = skip the checks that start the server (needs a
#                   registered exception, hatch "auth-dynamic:false")
#   OBSERVABILITY   the repository's observability.json = logs and request ids of the
#                   server (scripts/server_observability.py: x-request-id on every
#                   route, one JSON log line per request with the id, no personal
#                   data in the lines, console.* outside the kit's log helper). Empty = off
#   SLO             the server's slo.json (availability and p95 targets, alert limits),
#                   validated by scripts/slo.py. Empty = off
#   (always)        test time limits under 30 s fixed in tests and test configs
#                   (scripts/timeout_check.py), warning only
#   MODERN          "true" = Baseline CSS check (@eslint/css use-baseline) and Modern Web
#                   Guidance legacy-scan (old code with a native replacement), warning only
set -uo pipefail
KIT="${KIT:-$(cd "$(dirname "$0")/.." && pwd)}"
OUT="${OUT:-$PWD/.web-health}"
BIN="$KIT/tools/node_modules/.bin"
mkdir -p "$OUT"
args=(collect --root "$PWD")
log() { echo "::group::$1"; }
end() { echo "::endgroup::"; }

if [[ ! -x "$BIN/eslint" ]]; then
  (cd "$KIT/tools" && npm ci --ignore-scripts --no-fund --no-audit --loglevel=error) || { echo "::error::Could not install the kit's tools"; exit 1; }
fi

if [[ -n "${LINT_PATHS:-}" ]]; then
  log "ESLint"
  cfg="$KIT/tools/eslint.config.mjs"
  [[ -n "${ESLINT_CONFIG:-}" ]] && cfg="$ESLINT_CONFIG"
  # shellcheck disable=SC2086
  KIT_TYPED_FILES_OUT="$OUT/typed_files.json" KIT_LINT_ROOT="$PWD" "$BIN/eslint" --config "$cfg" --no-warn-ignored --no-error-on-unmatched-pattern --format json $LINT_PATHS > "$OUT/eslint.json"
  rc=$?
  if [[ $rc -gt 1 ]]; then echo "::error::ESLint did not run (exit $rc)"; exit 1; fi
  args+=(--eslint "$OUT/eslint.json")
  [[ -s "$OUT/typed_files.json" ]] && args+=(--typed-files "$OUT/typed_files.json")
  end
fi

if [[ -n "${TSC_PROJECTS:-}" ]]; then
  log "tsc"
  i=0
  while read -r dir; do
    [[ -z "$dir" ]] && continue
    i=$((i + 1))
    tsc="$dir/node_modules/.bin/tsc"
    [[ -x "$tsc" ]] || tsc="$BIN/tsc"
    (cd "$dir" && "$tsc" --noEmit -p . --pretty false) > "$OUT/tsc_$i.txt" 2>&1
    grep -c "error TS" "$OUT/tsc_$i.txt" || true
    args+=(--tsc "$dir:$OUT/tsc_$i.txt")
  done <<< "$TSC_PROJECTS"
  end
fi

if [[ -n "${HTML_GLOBS:-}" ]]; then
  log "html-validate"
  # The globs go to html-validate as written (set -f), so "site/**/*.html" also
  # matches site/index.html, which bash without globstar would miss.
  set -f
  # shellcheck disable=SC2086
  "$BIN/html-validate" --config "$KIT/tools/htmlvalidate.json" --formatter json $HTML_GLOBS > "$OUT/html.json"
  set +f
  [[ -s "$OUT/html.json" ]] || echo "[]" > "$OUT/html.json"
  args+=(--html "$OUT/html.json")
  end
fi

if [[ -n "${SITE_RULES:-}" ]]; then
  [[ "$SITE_RULES" == "absolute" || "$SITE_RULES" == "baseline" ]] \
    || { echo "::error::site-rules must be absolute or baseline, not '$SITE_RULES'"; exit 1; }
  [[ -n "${SITE_DIR:-}" ]] || { echo "::error::site-rules needs site-dir"; exit 1; }
  log "Site rules (cache, fonts, images)"
  python3 "$KIT/scripts/site_rules.py" check "$SITE_DIR" --mode "$SITE_RULES" \
    --config "${BUDGET_FILE:-web-budget.json}" ${HEADERS_FILE:+--headers "$HEADERS_FILE"} --mount "${SITE_MOUNT:-}" > "$OUT/site_rules.json" \
    || { echo "::error::site_rules.py did not run"; exit 1; }
  args+=(--site-rules "$OUT/site_rules.json")
  end
fi

if [[ -n "${SITE_DIR:-}" && -n "${SITE_MOUNT:-}" ]]; then
  mounted="$OUT/site"
  rm -rf "$mounted" && mkdir -p "$mounted$SITE_MOUNT" && cp -R "$SITE_DIR/." "$mounted$SITE_MOUNT/"
  SITE_DIR="$mounted"
fi

if [[ -n "${SITE_DIR:-}" ]]; then
  log "Broken links (only this site's own links)"
  # Our own static server, so root-relative links (/treinos/assets/...) resolve
  # the way they do on the real site; the check starts at each Lighthouse page.
  port=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')
  python3 -m http.server "$port" --bind 127.0.0.1 --directory "$SITE_DIR" > "$OUT/http.log" 2>&1 & SERVER=$!
  for _ in $(seq 1 50); do curl -s -o /dev/null "http://127.0.0.1:$port/" && break; sleep 0.1; done
  starts=()
  for p in ${LH_PATHS:-${SITE_MOUNT:-}/}; do starts+=("http://127.0.0.1:$port$p"); done
  skip='^https?://(?!(localhost|127\.0\.0\.1)[:/])'
  if [[ -n "${LINKS_SKIP_PATHS:-}" ]]; then
    alt=""
    for p in $LINKS_SKIP_PATHS; do
      [[ "$p" == /* ]] || { echo "::error::links-skip-paths: '$p' must start with /"; kill "$SERVER"; exit 1; }
      alt+="${alt:+|}$(printf '%s' "$p" | sed 's/[][\.^$*+?(){}|/]/\\&/g')"
    done
    skip+="|^http://127\\.0\\.0\\.1:$port($alt)([?#].*)?\$"
  fi
  "$BIN/linkinator" "${starts[@]}" --recurse --format json --skip "$skip" \
    > "$OUT/links.json" 2> "$OUT/links.err"
  kill "$SERVER" 2>/dev/null
  python3 -c 'import json,sys; json.load(open(sys.argv[1]))' "$OUT/links.json" 2>/dev/null \
    || { echo "::warning::linkinator gave no report"; cat "$OUT/links.err"; echo '{}' > "$OUT/links.json"; }
  args+=(--links "$OUT/links.json")
  end
fi

if [[ -n "${BUDGET_MODE:-}" ]]; then
  [[ "$BUDGET_MODE" == "absolute" || "$BUDGET_MODE" == "baseline" ]] \
    || { echo "::error::budget-mode must be absolute or baseline, not '$BUDGET_MODE'"; exit 1; }
  [[ -n "${SITE_DIR:-}" && -n "${LH_PATHS:-}" ]] \
    || { echo "::error::budget-mode needs site-dir and lighthouse-paths"; exit 1; }
fi

if [[ -n "${SITE_DIR:-}" && -n "${LH_PATHS:-}" ]]; then
  log "Lighthouse"
  rm -rf "$OUT/lhci" .lighthouseci
  urls=()
  for p in $LH_PATHS; do urls+=(--url="http://localhost$p"); done
  "$BIN/lhci" collect --staticDistDir="$SITE_DIR" "${urls[@]}" -n "${LH_RUNS:-3}" \
    --settings.chromeFlags="--headless=new --no-sandbox --disable-dev-shm-usage" \
    --settings.formFactor=mobile --settings.throttlingMethod=simulate > "$OUT/lhci.log" 2>&1 \
    || { echo "::warning::Lighthouse did not finish"; tail -20 "$OUT/lhci.log"; }
  [[ -d .lighthouseci ]] && mv .lighthouseci "$OUT/lhci"
  args+=(--lhci "$OUT/lhci" --lh-categories "${LH_CATEGORIES:-performance accessibility best-practices seo}")
  if [[ -n "${BUDGET_MODE:-}" ]]; then
    # Pages as Lighthouse saw them (under SITE_MOUNT when the site is mounted).
    python3 "$KIT/scripts/budget.py" check "$OUT/lhci" --mode "$BUDGET_MODE" \
      --config "${BUDGET_FILE:-web-budget.json}" --pages "$LH_PATHS" > "$OUT/budget.json" \
      || { echo "::error::budget.py did not run"; exit 1; }
    args+=(--budget "$OUT/budget.json")
  fi
  end
fi

if [[ -n "${BUNDLE_DIR:-}" ]]; then
  args+=(--bundle "$BUNDLE_DIR" --bundle-max-kb "${BUNDLE_MAX_KB:-0}")
  [[ -n "${BUNDLE_PARTS:-}" ]] && args+=(--bundle-parts "$BUNDLE_PARTS")
fi

if [[ -n "${AUDIT_DIRS:-}" ]]; then
  log "npm audit"
  i=0
  for dir in $AUDIT_DIRS; do
    i=$((i + 1))
    (cd "$dir" && npm audit --json --package-lock-only) > "$OUT/audit_$i.json" 2> "$OUT/audit_$i.err"
    python3 -c 'import json,sys; json.load(open(sys.argv[1]))["metadata"]' "$OUT/audit_$i.json" 2>/dev/null \
      || { echo "::warning::npm audit failed in $dir"; cat "$OUT/audit_$i.err"; echo '{}' > "$OUT/audit_$i.json"; }
    args+=(--audit "$dir:$OUT/audit_$i.json")
  done
  end
fi

if [[ -n "${TEST_COMMAND:-}" ]]; then
  log "Tests"
  bash -c "$TEST_COMMAND" 2>&1 | tee "$OUT/tests.txt"
  args+=(--tests "$OUT/tests.txt" --tests-exit "${PIPESTATUS[0]}")
  end
fi

dup_mode="${DUPLICATION:-warn}"
if [[ "$dup_mode" != "off" ]]; then
  [[ "$dup_mode" == "warn" || "$dup_mode" == "gate" ]] \
    || { echo "::error::duplication must be off, warn or gate, not '$dup_mode'"; exit 1; }
  log "Duplication (jscpd) and helper names"
  dup_flags=(--root "$PWD" --mode "$dup_mode" --paths "${DUPLICATION_PATHS:-${LINT_PATHS:-.}}"
             --ignore "${DUPLICATION_IGNORE:-}" --tolerance "${DUPLICATION_TOLERANCE:-0.5}"
             --min-lines "${DUPLICATION_MIN_LINES:-8}" --jscpd "$BIN/jscpd")
  [[ "${DUPLICATION_TESTS:-}" == "true" ]] && dup_flags+=(--tests)
  # A run that could not measure still writes its JSON (with "errors"): the panel
  # shows it, red in gate mode and yellow in warn mode.
  python3 "$KIT/scripts/duplication.py" check "${dup_flags[@]}" > "$OUT/duplication.json" \
    || echo "::warning::duplication check could not run (see the panel)"
  if [[ -s "$OUT/duplication.json" ]]; then
    args+=(--duplication "$OUT/duplication.json")
  elif [[ "$dup_mode" == "gate" ]]; then
    echo "::error::duplication.py wrote nothing"; exit 1
  fi
  end
fi

if [[ -n "${KNIP:-}" ]]; then
  [[ "$KNIP" == "absolute" || "$KNIP" == "baseline" ]] \
    || { echo "::error::knip must be absolute or baseline, not '$KNIP'"; exit 1; }
  log "Unused code (knip)"
  # knip loads the repo's own configs (vite.config, astro.config...), so the
  # repo's dependencies must be installed: without them it fails, and a run
  # with them and one without would not even find the same things.
  if [[ -f package.json ]] && python3 -c 'import json,sys; p=json.load(open("package.json")); sys.exit(0 if p.get("dependencies") or p.get("devDependencies") else 1)' \
     && [[ ! -d node_modules ]]; then
    echo "::error::knip needs the repo's dependencies: run npm ci (or your package manager) before web-ci"; exit 1
  fi
  # The repo's own knip config (knip.json, package.json "knip") is used when present.
  "$BIN/knip" --reporter json --no-exit-code --no-progress > "$OUT/knip.json" 2> "$OUT/knip.log" \
    || { echo "::error::knip did not run"; tail -20 "$OUT/knip.log"; exit 1; }
  args+=(--knip "$OUT/knip.json" --knip-mode "$KNIP")
  end
fi

if [[ -n "${SERVER_QUERIES:-}" ]]; then
  log "Database (N+1, routes, indexes)"
  python3 "$KIT/scripts/server_queries.py" check --config "$SERVER_QUERIES" --root "$PWD" > "$OUT/server_queries.json" \
    || { echo "::error::server_queries.py did not run"; exit 1; }
  args+=(--server-queries "$OUT/server_queries.json")
  src=()
  while IFS= read -r d; do [[ -n "$d" ]] && src+=("$d"); done \
    < <(python3 -c 'import json,sys; print("\n".join(json.load(open(sys.argv[1])).get("source", [])))' "$SERVER_QUERIES" 2>/dev/null)
  if [[ ${#src[@]} -gt 0 ]]; then
    node "$KIT/tools/query_in_loop.mjs" "$PWD" "${src[@]}" > "$OUT/query_loop.json" \
      || { echo "::warning::query-in-loop lint failed"; echo '[]' > "$OUT/query_loop.json"; }
    args+=(--query-loop "$OUT/query_loop.json")
  fi
  end
fi

log "Login (policy A0-A7)"
auth_flags=(--root "$PWD" --repo "${GITHUB_REPOSITORY:-}")
[[ "${AUTH_DYNAMIC:-true}" == "false" ]] && auth_flags+=(--no-dynamic)
auth_config="${AUTH_CONFIG:-.quality/auth.json}"
if [[ "$auth_config" == "off" ]]; then auth_flags+=(--off); auth_config=".quality/auth.json"; fi
python3 "$KIT/scripts/auth_check.py" check --config "$auth_config" "${auth_flags[@]}" > "$OUT/auth.json" \
  || { echo "::error::auth_check.py did not run"; exit 1; }
args+=(--auth "$OUT/auth.json")
end

if [[ -n "${OBSERVABILITY:-}" ]]; then
  log "Logs and request ids"
  python3 "$KIT/scripts/server_observability.py" check --config "$OBSERVABILITY" --root "$PWD" > "$OUT/observability.json" \
    || { echo "::error::server_observability.py did not run"; exit 1; }
  args+=(--observability "$OUT/observability.json")
  end
fi

if [[ -n "${SLO:-}" ]]; then
  python3 "$KIT/scripts/slo.py" validate --file "$SLO" --root "$PWD" > "$OUT/slo.json" \
    || { echo "::error::slo.py did not run"; exit 1; }
  args+=(--slo "$OUT/slo.json")
fi

if [[ "${DATA_GUARD:-}" == "true" ]]; then
  python3 "$KIT/scripts/data_guard.py" --root "$PWD" > "$OUT/data.json"
  args+=(--data "$OUT/data.json")
fi

if [[ -n "${SMELLS:-}" ]]; then
  [[ "$SMELLS" == "warn" || "$SMELLS" == "gate" ]] \
    || { echo "::error::smells must be warn or gate, not '$SMELLS'"; exit 1; }
  log "Code smells (error thrown away around a write, mixed clocks)"
  read -r -a smell_src <<< "${SMELLS_PATHS:-${LINT_PATHS:-}}"
  [[ ${#smell_src[@]} -gt 0 ]] || { echo "::error::smells needs smells-paths (or lint-paths)"; exit 1; }
  node "$KIT/tools/smells.mjs" "$PWD" "${smell_src[@]}" > "$OUT/smells.json" \
    || { echo "::error::smells.mjs did not run"; exit 1; }
  args+=(--smells "$OUT/smells.json" --smells-mode "$SMELLS")
  end
fi

# Short fixed test time limits (CI floor 30 s): always on, warning only.
python3 "$KIT/scripts/timeout_check.py" "$PWD" > "$OUT/timeouts.json" \
  || { echo "::warning::timeout_check.py did not run"; echo '[]' > "$OUT/timeouts.json"; }
args+=(--timeouts "$OUT/timeouts.json")

if [[ "${MODERN:-}" == "true" ]]; then
  log "Modern web (Baseline CSS, legacy-scan)"
  KIT_LINT_ROOT="$PWD" "$BIN/eslint" --config "$KIT/tools/eslint.css.config.mjs" --no-warn-ignored \
    --format json . > "$OUT/modern.json"
  rc=$?
  if [[ $rc -gt 1 ]]; then echo "::error::ESLint (Baseline CSS) did not run (exit $rc)"; exit 1; fi
  args+=(--modern "$OUT/modern.json")
  # Old code with a native replacement (Modern Web Guidance by the Chrome,
  # Edge, Firefox and MDN teams), on the same paths as the lint.
  i=0
  for dir in ${LINT_PATHS:-.}; do
    [[ -d "$dir" ]] || continue
    i=$((i + 1))
    DISABLE_TELEMETRY=1 "$BIN/modern-web-guidance" legacy-scan "$dir" --json ${MWG_INCLUDE_TESTS:+--include-docs-and-tests} > "$OUT/legacy_$i.json" 2> "$OUT/legacy_$i.err" \
      || { echo "::warning::legacy-scan failed in $dir"; cat "$OUT/legacy_$i.err"; echo '{}' > "$OUT/legacy_$i.json"; }
    args+=(--legacy "$dir:$OUT/legacy_$i.json")
  done
  end
fi

python3 "$KIT/scripts/web_health.py" "${args[@]}" > "$OUT/health.json"
