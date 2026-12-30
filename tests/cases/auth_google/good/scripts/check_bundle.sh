#!/usr/bin/env bash
# The production bundle never holds the fake login.
set -euo pipefail
npx wrangler deploy --dry-run --outdir .bundle
if grep -rq "fake-login-7c1e" .bundle; then echo "the fake login is in the production bundle"; exit 1; fi
