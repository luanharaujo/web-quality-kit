#!/usr/bin/env bash
# Browser for the interaction checks (actions/interaction).
#   BROWSER_MODE  "playwright" (default) or "system"
#   RUNNER_KIND   runner.environment: "github-hosted" or "self-hosted"
#   PW            the pinned Playwright CLI
# "system" on any runner that is not GitHub-hosted uses only the browser at
# CHROME_PATH: it installs and downloads no browser, and fails without it.
set -euo pipefail
mode="${BROWSER_MODE:-playwright}"
case "$mode" in
  playwright | system) ;;
  *)
    echo "::error::browser must be \"playwright\" or \"system\", got \"$mode\""
    exit 1
    ;;
esac

if [[ "$mode" == "system" && "${RUNNER_KIND:-}" != "github-hosted" ]]; then
  path="${CHROME_PATH:-}"
  if [[ "$path" != /* || ! -f "$path" || ! -x "$path" ]]; then
    echo "::error::browser: system needs CHROME_PATH set to the absolute path of an executable browser on this runner, got \"$path\". No browser is downloaded."
    exit 1
  fi
  echo "Browser from CHROME_PATH: $path (no browser installed)"
  exit 0
fi

# Uses the image's browsers (PLAYWRIGHT_BROWSERS_PATH) when they match
# this Playwright; otherwise downloads Chromium once to the tool cache.
if "$PW" install chromium >/dev/null 2>&1; then exit 0; fi
dir="${RUNNER_TOOL_CACHE:-$RUNNER_TEMP}/ms-playwright"
echo "PLAYWRIGHT_BROWSERS_PATH=$dir" >> "$GITHUB_ENV"
if [[ "${RUNNER_KIND:-}" == "github-hosted" ]]; then
  PLAYWRIGHT_BROWSERS_PATH="$dir" "$PW" install --with-deps chromium
else
  PLAYWRIGHT_BROWSERS_PATH="$dir" "$PW" install chromium
fi
