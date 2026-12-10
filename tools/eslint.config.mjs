// The kit's ESLint rules for repositories without their own config.
// Type-aware rules (promises) run only on .ts/.tsx files that a tsconfig of the
// repository covers; everything else gets the untyped rules and a warning on
// stderr. Never breaks a repository without a tsconfig.
import fs from "node:fs";
import path from "node:path";
import ts from "typescript";
import js from "@eslint/js";
import tseslint from "typescript-eslint";
import reactHooks from "eslint-plugin-react-hooks";
import globals from "globals";

const ROOT = process.env.KIT_LINT_ROOT || process.cwd();

// tsconfig.json at the root, plus the projects it references (solution style).
function findProjects(root) {
  // Root tsconfig missing = no typed lint (not invalid); a missing reference is invalid.
  const seen = new Set();
  const invalid = [];
  const files = new Set();
  const visit = (cfgPath, isRoot = false) => {
    if (seen.has(cfgPath) || invalid.includes(cfgPath)) return;
    if (!fs.existsSync(cfgPath)) {
      if (!isRoot) invalid.push(cfgPath);
      return;
    }
    const parsed = ts.getParsedCommandLineOfConfigFile(
      cfgPath, {}, { ...ts.sys, onUnRecoverableConfigFileDiagnostic: () => {} });
    // An invalid tsconfig (syntax, bad option) would be a fatal parser error in
    // every file: leave it out and lint those files without types.
    if (!parsed || parsed.errors.some((e) => e.category === ts.DiagnosticCategory.Error
        && e.code !== 18003)) {
      invalid.push(cfgPath);
      return;
    }
    seen.add(cfgPath);
    for (const f of parsed.fileNames) files.add(path.resolve(f));
    for (const ref of parsed.projectReferences || []) {
      visit(fs.statSync(ref.path, { throwIfNoEntry: false })?.isDirectory()
        ? path.join(ref.path, "tsconfig.json") : ref.path);
    }
  };
  visit(path.join(root, "tsconfig.json"), true);
  return { invalid, projects: [...seen], files: [...files].filter((f) => /\.(ts|tsx|mts|cts)$/.test(f)
    && !f.includes(`${path.sep}node_modules${path.sep}`)) };
}

function countTsOutside(root, covered) {
  let n = 0;
  root = fs.realpathSync(root);
  const walk = (dir) => {
    for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
      if (["node_modules", "dist", ".git", ".wrangler", "vendor"].includes(e.name)) continue;
      const full = path.join(dir, e.name);
      if (e.isDirectory()) walk(full);
      else if (/\.(ts|tsx|mts|cts)$/.test(e.name) && !/\.d\.[mc]?ts$/.test(e.name) && !covered.has(full)) n++;
    }
  };
  try { walk(root); } catch { /* unreadable tree: no count */ }
  return n;
}

// A real path is a pattern in `files`: [id].ts, (group), {a} must match themselves.
const globEscape = (p) => p.replace(/[[\]{}*?()!\\]/g, "\\$&");

// The app's copies of kit templates that a check requires to be byte-identical
// (server-queries, server-observability), so the app cannot fix their lint.
// An edited copy is linted in full.
const normalized = (file) => fs.readFileSync(file, "utf8").replaceAll("\r\n", "\n");
const COPIES = new Map(["d1_queries.ts", "observe.ts"].map(
  (name) => [name, normalized(new URL(`../templates/server/${name}`, import.meta.url))]));
function isKitCopy(file) {
  const template = COPIES.get(path.basename(file));
  if (template === undefined) return false;
  try {
    return normalized(file) === template;
  } catch {
    return false;
  }
}

const typed = findProjects(ROOT);
if (typed.invalid.length > 0) {
  console.error(`::warning::Typed lint skipped: invalid tsconfig (${typed.invalid.map((f) => path.relative(ROOT, f)).join(", ")}); ` +
                "those files are linted without types");
}
if (typed.projects.length === 0 && typed.invalid.length === 0) {
  console.error("::warning::Typed lint skipped: no tsconfig.json at the repository root " +
                "(no-floating-promises, no-misused-promises, await-thenable are off)");
} else {
  const outside = countTsOutside(ROOT, new Set(typed.files.map((f) => fs.realpathSync(f))));
  if (outside > 0) {
    console.error(`::warning::Typed lint skipped for ${outside} .ts/.tsx file(s) not covered by a tsconfig`);
  }
}

// The files that really get the typed rules, for the health record (KIT_TYPED_FILES_OUT):
// a later run needs it to tell old code newly covered from new code.
if (process.env.KIT_TYPED_FILES_OUT) {
  const realRoot = fs.realpathSync(ROOT);
  const list = typed.files.map((f) => path.relative(realRoot, fs.realpathSync(f)).split(path.sep).join("/")).sort();
  fs.writeFileSync(process.env.KIT_TYPED_FILES_OUT, JSON.stringify(list));
}

export default tseslint.config(
  {
    basePath: ROOT,
    ignores: ["**/node_modules/**", "**/dist/**", "**/vendor/**", "**/*.min.js", "**/.wrangler/**",
              "**/.lighthouseci/**", "**/assets/*-*.js"],
  },
  {
    basePath: ROOT,
    files: ["**/*.{js,mjs,cjs,ts,tsx,jsx,mts,cts}"],
    extends: [js.configs.recommended, ...tseslint.configs.recommended],
    plugins: { "react-hooks": reactHooks },
    languageOptions: {
      ecmaVersion: "latest",
      sourceType: "module",
      globals: { ...globals.browser, ...globals.node, ...globals.serviceworker },
    },
    rules: {
      ...reactHooks.configs.recommended.rules,
      // An unused "catch (e)" or "_arg" is a choice, not a bug.
      "@typescript-eslint/no-unused-vars": ["error", { caughtErrors: "none", argsIgnorePattern: "^_",
                                                       varsIgnorePattern: "^_" }],
      complexity: ["warn", 15],
      "max-lines-per-function": ["warn", { max: 120, skipBlankLines: true, skipComments: true }],
      "max-depth": ["warn", 4],
      "max-params": ["warn", 5],
      "max-lines": ["warn", { max: 800, skipBlankLines: true, skipComments: true }],
    },
  },
  { basePath: ROOT, files: [isKitCopy], rules: { "@typescript-eslint/no-explicit-any": "off" } },
  // Type-aware promise rules, only for files a tsconfig covers.
  ...(typed.files.length === 0 ? [] : [{
    basePath: ROOT,
    // Relative to the real root: a symlinked temp dir (macOS /var) must still match.
    files: typed.files.map((f) => globEscape(path.relative(fs.realpathSync(ROOT), fs.realpathSync(f)).split(path.sep).join("/"))),
    plugins: { "@typescript-eslint": tseslint.plugin },
    languageOptions: { parserOptions: { project: typed.projects, tsconfigRootDir: ROOT } },
    rules: {
      "@typescript-eslint/no-floating-promises": "error",
      "@typescript-eslint/no-misused-promises": "error",
      "@typescript-eslint/await-thenable": "error",
    },
  }]),
);
