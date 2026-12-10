# Changelog

## 1.32.0

- Type-aware lint for promises: `@typescript-eslint/no-floating-promises`, `no-misused-promises` and `await-thenable` on `.ts`/`.tsx` files covered by the repository's root `tsconfig.json`. No tsconfig or a file outside it: the rules are skipped with a warning, never a failure. A case new compared with main fails, an old one only warns (the existing comparison). The first run after upgrading compares with numbers taken without these rules: their cases (and those of `.mts`/`.cts` files) only warn. Paths with `[ ] { } * ? ( ) !` are matched literally. The same holds for old files that become typed when a repository adds or widens its tsconfig.
