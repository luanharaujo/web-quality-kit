// node sql_literals.mjs <root> <dir>...: the SQL written as a fixed string in
// prepare(...) / exec(...), for the index check of server_queries.py:
// {"queries": [{"file", "line", "sql"}], "dynamic": N}.
//
// Fixed = a string, a template with no ${}, or those joined with +. Anything
// else is only counted in "dynamic": its text exists when the code runs.
import fs from 'node:fs'
import path from 'node:path'
import ts from 'typescript'

const CALLS = new Set(['prepare', 'exec'])
const SQL = /^(select|with|insert|update|delete|replace)\b/i
const EXT = /\.(m|c)?(j|t)sx?$/
const SKIP = new Set(['node_modules', '.git', '.wrangler', 'dist', 'build', 'coverage'])

const [root, ...dirs] = process.argv.slice(2)
const queries = []
let dynamic = 0

function files(dir) {
  const out = []
  if (!fs.existsSync(dir)) { console.error(`source not found: ${dir}`); process.exit(2) }
  if (fs.statSync(dir).isFile()) return EXT.test(dir) ? [dir] : out
  for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
    if (SKIP.has(e.name)) continue
    const p = path.join(dir, e.name)
    if (e.isDirectory()) out.push(...files(p))
    else if (EXT.test(e.name) && !/\.(test|spec)\./.test(e.name) && !e.name.endsWith('.d.ts')) out.push(p)
  }
  return out
}

// Skips leading comments one at a time (a single regex for this backtracks badly).
function isSql(text) {
  let rest = text.trimStart()
  while (rest.startsWith('--') || rest.startsWith('/*')) {
    const close = rest.startsWith('--') ? '\n' : '*/'
    const end = rest.indexOf(close, 2)
    if (end < 0) return false
    rest = rest.slice(end + close.length).trimStart()
  }
  return SQL.test(rest)
}

function fixed(node) {
  if (ts.isStringLiteral(node) || ts.isNoSubstitutionTemplateLiteral(node)) return node.text
  if (ts.isParenthesizedExpression(node)) return fixed(node.expression)
  if (ts.isBinaryExpression(node) && node.operatorToken.kind === ts.SyntaxKind.PlusToken) {
    const a = fixed(node.left)
    const b = fixed(node.right)
    return a === null || b === null ? null : a + b
  }
  return null
}

for (const dir of dirs) {
  for (const file of files(path.resolve(root, dir))) {
    const sf = ts.createSourceFile(file, fs.readFileSync(file, 'utf8'), ts.ScriptTarget.Latest, true)
    const visit = (node) => {
      if (ts.isCallExpression(node) && ts.isPropertyAccessExpression(node.expression) &&
          CALLS.has(node.expression.name.text) && node.arguments.length > 0 &&
          !ts.isRegularExpressionLiteral(node.expression.expression)) {
        const text = fixed(node.arguments[0])
        if (text === null) {
          if (node.expression.name.text === 'prepare') dynamic += 1
        } else if (isSql(text)) {
          const { line } = sf.getLineAndCharacterOfPosition(node.arguments[0].getStart(sf))
          queries.push({ file: path.relative(root, file), line: line + 1, sql: text })
        }
      }
      ts.forEachChild(node, visit)
    }
    visit(sf)
  }
}
queries.sort((a, b) => a.file.localeCompare(b.file) || a.line - b.line)
process.stdout.write(JSON.stringify({ queries, dynamic }) + '\n')
