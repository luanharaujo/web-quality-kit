# Changelog

## 1.42.0

- `pr-description`: new input `cost-line` ("false" by default). With "true", the description must have a line with the measured cost and how it was measured: `Cost: 3 ms of CPU (staging metrics)`, or `Cost: 0 (docs only)`. Nothing changes for a repository that does not set it. Proof: `tests/test_pr_description.py`.

## 1.41.0

- Login check, rule A8, server checks: the app runs against a local Google (`GOOGLE_OIDC_URL`) and must refuse a replayed callback, a wrong `state`, a missing cookie, wrong `iss`, `aud`, `nonce` or `exp`, and an override that only looks local. The `no_dynamic:<route>` exceptions of the two Google routes are no longer needed when `server` is declared; a repository that keeps them is left as before. See `templates/auth-google.json`.
- A8 reads more strictly: a refusal must `return` or `throw`; a route registered with a list of functions is read; a token handed on under another name is found; a script of `package.json` counts only when a workflow runs it.
- `token-kept` looks only at the files of the Google sign-in: another integration's token no longer fails A8.
- A sign in with Google (authorization address with `openid`) that is not declared now fails A0.

## 1.40.0

- Login check: new method `google_oidc` (sign in with Google, for a site open to the public) with the route kinds `oauth_start` and `oauth_callback`, the only two that need no Turnstile. Rule A8 reads the source: the request (fixed scopes, PKCE S256, constant `redirect_uri`), the order in the callback (rate limit, state, exchange, claims, D1), the `iss`, `aud`, `exp` and `nonce` claims, no Google token stored or logged, `invocation_logs: false`, and a fake login kept out of production. It follows Hono routes, sub-apps and middleware. Template: `templates/auth-google.json`.
- The server checks do not cover these two routes yet: each needs the `no_dynamic:<route>` exception.
- Nothing changes for a repository that does not declare `google_oidc`.

## 1.37.0

- New `actions/db-indexes`: index check of every SQL an end-to-end suite ran, from the lines the query counter prints with `DB_SQL_LOG=1` (localhost only). Fails when no query was collected.
- **The app's copy of `d1_queries.ts` must be copied again.** `DB_SQL_LOG` in a wrangler config is an error.

## 1.36.0

- Index check (`server-queries`): a scan of a whole index in a query with `WHERE` is now a missing index. Before, any `SCAN ... USING INDEX` passed, although it reads every row.
- The index check also reads every fixed SQL string in `source` (`tools/sql_literals.mjs`), not only the SQL of the tested routes.
- `baseline.scans` entries need a deadline (`until`); past it the panel warns. New `exempt_queries` (with a reason) and the `scans` subcommand, which prints baseline entries.
- **Upgrading needs a change in `server-queries.json`:** see the README.

## 1.32.0

- Type-aware lint for promises: `@typescript-eslint/no-floating-promises`, `no-misused-promises` and `await-thenable` on `.ts`/`.tsx` files covered by the repository's root `tsconfig.json`. No tsconfig or a file outside it: the rules are skipped with a warning, never a failure. A case new compared with main fails, an old one only warns (the existing comparison). The first run after upgrading compares with numbers taken without these rules: their cases (and those of `.mts`/`.cts` files) only warn. Paths with `[ ] { } * ? ( ) !` are matched literally. The same holds for old files that become typed when a repository adds or widens its tsconfig.
