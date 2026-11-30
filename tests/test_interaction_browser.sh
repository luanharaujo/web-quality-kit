#!/usr/bin/env bash
# Proof of the interaction action's browser step: with browser: system a
# self-hosted runner never downloads a browser, and fails without CHROME_PATH.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
kit="$here/.."
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

# A fake Playwright that records every call; FAIL_FIRST makes the plain
# install fail, as on a runner whose image has another Chromium.
cat > "$tmp/pw" <<'PW'
#!/usr/bin/env bash
echo "$*" >> "$CALLS"
[[ -n "${FAIL_FIRST:-}" && "$*" == "install chromium" && -z "${PLAYWRIGHT_BROWSERS_PATH:-}" ]] && exit 1
exit 0
PW
printf '#!/bin/sh\n' > "$tmp/chrome"
chmod +x "$tmp/pw" "$tmp/chrome"
printf 'x' > "$tmp/not-executable"

fails=0
# run <name> <expected exit> <expected calls> [VAR=value ...]
run() {
  local name="$1" want_rc="$2" want_calls="$3" rc=0 calls
  shift 3
  : > "$tmp/calls"
  : > "$tmp/env"
  env -u CHROME_PATH -u PLAYWRIGHT_BROWSERS_PATH -u BROWSER_MODE -u RUNNER_KIND -u FAIL_FIRST \
    PW="$tmp/pw" CALLS="$tmp/calls" GITHUB_ENV="$tmp/env" RUNNER_TEMP="$tmp" RUNNER_TOOL_CACHE="$tmp/cache" \
    "$@" bash "$kit/scripts/interaction_browser.sh" > "$tmp/log" 2>&1 || rc=$?
  calls="$(paste -sd';' - < "$tmp/calls")"
  if [[ "$rc" == "$want_rc" && "$calls" == "$want_calls" ]]; then
    echo "ok   $name"
  else
    echo "FAIL $name: exit $rc (want $want_rc), calls \"$calls\" (want \"$want_calls\")"
    cat "$tmp/log"
    fails=1
  fi
}

sys=(BROWSER_MODE=system RUNNER_KIND=self-hosted FAIL_FIRST=1)
run "system, no CHROME_PATH: fails, installs no browser" 1 "" "${sys[@]}"
run "system, missing file: fails" 1 "" "${sys[@]}" CHROME_PATH="$tmp/nowhere"
run "system, not executable: fails" 1 "" "${sys[@]}" CHROME_PATH="$tmp/not-executable"
run "system, a directory: fails" 1 "" "${sys[@]}" CHROME_PATH="$tmp"
run "system, relative path: fails" 1 "" "${sys[@]}" CHROME_PATH=bin/sh
run "system, unknown runner kind counts as self-hosted" 1 "" BROWSER_MODE=system FAIL_FIRST=1
run "system, executable CHROME_PATH: installs no browser" 0 "" "${sys[@]}" CHROME_PATH="$tmp/chrome"
run "system on GitHub-hosted: as before" 0 "install chromium" BROWSER_MODE=system RUNNER_KIND=github-hosted
run "default: image browsers match" 0 "install chromium" RUNNER_KIND=self-hosted
run "default, self-hosted without a match: downloads" 0 "install chromium;install chromium" RUNNER_KIND=self-hosted FAIL_FIRST=1
run "default, GitHub-hosted without a match: with deps" 0 "install chromium;install --with-deps chromium" RUNNER_KIND=github-hosted FAIL_FIRST=1
run "misspelled mode: fails" 1 "" BROWSER_MODE=System RUNNER_KIND=self-hosted

# The action really runs this script, with the input and the runner's kind.
action="$kit/actions/interaction/action.yml"
for line in 'BROWSER_MODE: ${{ inputs.browser }}' 'RUNNER_KIND: ${{ runner.environment }}' \
  'run: bash "$KIT/scripts/interaction_browser.sh"'; do
  grep -qF "$line" "$action" || { echo "FAIL action.yml lacks: $line"; fails=1; }
done
if grep -qE '(playwright|"\$PW") install' "$action"; then
  echo "FAIL action.yml installs a browser outside the script"
  fails=1
fi
exit $fails
