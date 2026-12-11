// node smells.mjs <root> <dir|file>...: two code smells of TS/JS servers and
// apps, as cases for web_health.py:
// [{"file", "line", "rule", "text", "detail"}]
//
// swallowed-error: a failure thrown away around a write (or a read that
// decides one):
//   - an empty `catch {}` / `catch (e) {}` (or one that only returns nothing,
//     null or undefined) whose try block holds a write: `.run()` `.batch()`
//     `.exec()` on a database, `.put()` / `.delete()` on a binding (receiver
//     named env, storage, bucket, kv, r2, namespace), or fetch with method
//     POST, PUT, PATCH or DELETE;
//   - `.catch(() => null | undefined | {} | [] | false | void 0 | "")`, or an
//     empty callback, chained to a write, to a database read (`prepare(...)`
//     ending in `.first()` `.all()` `.raw()`), or to any other call or promise.
//     Not flagged: reading a body or closing (`.json()` `.text()`
//     `.arrayBuffer()` `.blob()` `.formData()` `.clone()` `.cancel()`
//     `.close()`), `import()` and a fetch that is not a POST, PUT, PATCH or DELETE.
//   A callback or catch body that does anything else (a log, a rethrow, a
//   return of a value) is a handled error and is not flagged.
//   A deliberate swallow carries `// tolerant-read: <reason>` (a reason is
//   required) on the same line, inside the catch block, or on the line before
//   the statement.
// mixed-clock: performance.now() (a monotonic clock) and Date.now() / new
// Date() (the wall clock) in one arithmetic or comparison expression, directly
// or through local variables. Neither alone is flagged, and an expression
// using performance.timeOrigin (the legitimate conversion) is not either.
import fs from 'node:fs'
import path from 'node:path'
import ts from 'typescript'

const EXT = /\.(m|c)?(j|t)sx?$/
const SKIP = new Set(['node_modules', '.git', '.wrangler', 'dist', 'build', 'coverage'])
const MARKER = /tolerant-read:[ \t]*[^\s*\/]/
const DB = /\bdb\b|[a-z]db\b|prepare\(|\.bind\(|sql|storage|database|\bd1\b/i
const BINDING = /\benv\b|storage|bucket|\bkv\b|\br2\b|namespace|caches?\b/i
const READS_OK = new Set(['json', 'text', 'arrayBuffer', 'blob', 'formData', 'clone', 'cancel', 'close'])
const WRITE_METHODS = /^(POST|PUT|PATCH|DELETE)$/i

const [root, ...targets] = process.argv.slice(2)

function files(p) {
  if (!fs.existsSync(p)) { console.error(`source not found: ${p}`); process.exit(2) }
  if (fs.statSync(p).isFile()) return EXT.test(p) ? [p] : []
  const out = []
  for (const e of fs.readdirSync(p, { withFileTypes: true })) {
    if (SKIP.has(e.name)) continue
    const q = path.join(p, e.name)
    if (e.isDirectory()) out.push(...files(q))
    else if (EXT.test(e.name) && !/\.(test|spec)\./.test(e.name) && !e.name.endsWith('.d.ts')) out.push(q)
  }
  return out
}

const unwrap = (n) => {
  while (n && (ts.isParenthesizedExpression(n) || ts.isAsExpression(n) || ts.isNonNullExpression(n) ||
         ts.isSatisfiesExpression?.(n) || ts.isAwaitExpression(n))) n = n.expression
  return n
}
const calleeName = (call) => ts.isPropertyAccessExpression(call.expression) ? call.expression.name.text
  : ts.isIdentifier(call.expression) ? call.expression.text : null
const receiverText = (call) => ts.isPropertyAccessExpression(call.expression) ? call.expression.expression.getText() : ''

// A literal that carries no information about the failure.
function silentValue(n) {
  n = unwrap(n)
  if (!n) return true
  if (n.kind === ts.SyntaxKind.NullKeyword || n.kind === ts.SyntaxKind.FalseKeyword) return true
  if (ts.isIdentifier(n)) return n.text === 'undefined'
  if (ts.isVoidExpression(n)) return true
  if (ts.isObjectLiteralExpression(n)) return n.properties.length === 0
  if (ts.isArrayLiteralExpression(n)) return n.elements.length === 0
  if (ts.isStringLiteral(n) || ts.isNoSubstitutionTemplateLiteral(n)) return n.text === ''
  return false
}

// A block that handles nothing: no statement, or only `return` / `return null`.
function silentBlock(b) {
  if (b.statements.length === 0) return true
  if (b.statements.length > 1) return false
  const s = b.statements[0]
  return ts.isReturnStatement(s) && silentValue(s.expression)
}

function silentCallback(cb) {
  cb = unwrap(cb)
  if (!cb || !(ts.isArrowFunction(cb) || ts.isFunctionExpression(cb))) return false
  return ts.isBlock(cb.body) ? silentBlock(cb.body) : silentValue(cb.body)
}

function writeFetch(call) {
  const name = calleeName(call)
  if (name !== 'fetch') return false
  const opts = (a) => a && ts.isObjectLiteralExpression(a) && a.properties.some((p) =>
    ts.isPropertyAssignment(p) && p.name.getText() === 'method' &&
    (ts.isStringLiteral(p.initializer) || ts.isNoSubstitutionTemplateLiteral(p.initializer)) && WRITE_METHODS.test(p.initializer.text))
  const [first, second] = call.arguments
  if (opts(second)) return true
  const req = first && unwrap(first)
  return !!req && ts.isNewExpression(req) && req.expression.getText() === 'Request' && opts(req.arguments?.[1])
}

function isWrite(call) {
  const name = calleeName(call)
  if (!name) return false
  const r = receiverText(call)
  if (['run', 'batch', 'exec'].includes(name) && ts.isPropertyAccessExpression(call.expression)) return DB.test(r)
  if (['put', 'delete'].includes(name) && ts.isPropertyAccessExpression(call.expression)) return BINDING.test(r)
  return writeFetch(call)
}

function isDbRead(call) {
  const name = calleeName(call)
  return ['first', 'all', 'raw'].includes(name) && ts.isPropertyAccessExpression(call.expression) && /prepare\(/.test(receiverText(call))
}

function anyCall(node, test) {
  let found = null
  const visit = (n) => {
    if (found) return
    if (ts.isCallExpression(n) && test(n)) { found = n; return }
    ts.forEachChild(n, visit)
  }
  visit(node)
  return found
}

// --- mixed clock ---------------------------------------------------------------

const ARITH = new Set([ts.SyntaxKind.MinusToken, ts.SyntaxKind.PlusToken, ts.SyntaxKind.AsteriskToken, ts.SyntaxKind.SlashToken,
  ts.SyntaxKind.LessThanToken, ts.SyntaxKind.LessThanEqualsToken, ts.SyntaxKind.GreaterThanToken,
  ts.SyntaxKind.GreaterThanEqualsToken, ts.SyntaxKind.EqualsEqualsToken, ts.SyntaxKind.EqualsEqualsEqualsToken,
  ts.SyntaxKind.ExclamationEqualsToken, ts.SyntaxKind.ExclamationEqualsEqualsToken])
const PASS = new Set(['getTime', 'valueOf', 'round', 'floor', 'ceil', 'trunc', 'abs', 'Number', 'max', 'min', 'toFixed'])
const ASSIGN = new Set([ts.SyntaxKind.EqualsToken, ts.SyntaxKind.PlusEqualsToken, ts.SyntaxKind.MinusEqualsToken])

const isScope = (n) => ts.isFunctionLike(n) || ts.isSourceFile(n)
const scopeOf = (n) => { for (let p = n.parent; p; p = p.parent) if (isScope(p)) return p; return null }

function mixedClock(sf, add) {
  // name -> clocks, per function (or the file): every initializer and assignment.
  const vars = new Map()
  const defs = []
  const visit = (n) => {
    // A declaration without a value, a parameter or a catch variable shadows
    // an outer name: it starts with no clock.
    if (ts.isVariableDeclaration(n) && ts.isIdentifier(n.name)) defs.push([scopeOf(n), n.name.text, n.initializer || null])
    if (ts.isParameter(n) && ts.isIdentifier(n.name)) defs.push([scopeOf(n), n.name.text, n.initializer || null])
    if (ts.isBinaryExpression(n) && ASSIGN.has(n.operatorToken.kind) && ts.isIdentifier(n.left)) {
      defs.push([scopeOf(n), n.left.text, n.operatorToken.kind === ts.SyntaxKind.EqualsToken ? n.right : n])
    }
    ts.forEachChild(n, visit)
  }
  visit(sf)
  const lookup = (id) => {
    for (let s = scopeOf(id); s; s = scopeOf(s)) { const m = vars.get(s); if (m?.has(id.text)) return m.get(id.text) }
    return new Set()
  }
  const hasOrigin = (n) => /\btimeOrigin\b/.test(n.getText())
  const clocks = (n) => {
    n = unwrap(n)
    const out = new Set()
    if (!n) return out
    if (ts.isCallExpression(n)) {
      const t = n.expression.getText()
      if (/^((window|self|globalThis)\.)?performance\.now$/.test(t)) return new Set(['perf'])
      if (t === 'Date.now') return new Set(['wall'])
      const name = calleeName(n)
      if (PASS.has(name)) {
        if (ts.isPropertyAccessExpression(n.expression)) for (const c of clocks(n.expression.expression)) out.add(c)
        for (const a of n.arguments) for (const c of clocks(a)) out.add(c)
      }
      return out
    }
    if (ts.isNewExpression(n) && n.expression.getText() === 'Date') {
      if (!n.arguments?.length) return new Set(['wall'])
      for (const a of n.arguments) for (const c of clocks(a)) out.add(c)
      return out
    }
    if (ts.isIdentifier(n)) return lookup(n)
    if (ts.isBinaryExpression(n)) {
      if (hasOrigin(n)) return new Set(['wall'])
      const l = clocks(n.left), r = clocks(n.right)
      // Two readings of the same clock subtracted are a duration: no clock.
      if (n.operatorToken.kind === ts.SyntaxKind.MinusToken && l.size === 1 && r.size === 1 && [...l][0] === [...r][0]) return out
      for (const c of l) out.add(c)
      for (const c of r) out.add(c)
      return out
    }
    if (ts.isPrefixUnaryExpression(n)) return clocks(n.operand)
    if (ts.isConditionalExpression(n)) { for (const c of clocks(n.whenTrue)) out.add(c); for (const c of clocks(n.whenFalse)) out.add(c) }
    return out
  }
  for (let pass = 0; pass < 4; pass++) {
    for (const [s, name, init] of defs) {
      const m = vars.get(s) || vars.set(s, new Map()).get(s)
      const cur = m.get(name) || new Set()
      if (init) for (const c of clocks(init)) cur.add(c)
      m.set(name, cur)
    }
  }
  const check = (n) => {
    if (ts.isBinaryExpression(n) && ARITH.has(n.operatorToken.kind) && !hasOrigin(n)) {
      const l = clocks(n.left), r = clocks(n.right)
      const mixed = (l.has('perf') && r.has('wall')) || (l.has('wall') && r.has('perf'))
      // A nested mix is reported where it happens, not again by the expressions around it.
      const inner = [n.left, n.right].some((x) => { x = unwrap(x); return ts.isBinaryExpression(x) && ARITH.has(x.operatorToken.kind) && !hasOrigin(x) && (() => {
        const a = clocks(x.left), b = clocks(x.right)
        return (a.has('perf') && b.has('wall')) || (a.has('wall') && b.has('perf'))
      })() })
      if (mixed && !inner) add(n, 'mixed-clock', 'performance.now() and Date.now() / new Date() in one expression')
    }
    ts.forEachChild(n, check)
  }
  check(sf)
}

// --- swallowed error -----------------------------------------------------------

const cases = []
for (const t of targets) {
  for (const file of files(path.resolve(root, t))) {
    const text = fs.readFileSync(file, 'utf8')
    const sf = ts.createSourceFile(file, text, ts.ScriptTarget.Latest, true)
    const lines = text.split('\n')
    const lineOf = (pos) => sf.getLineAndCharacterOfPosition(pos).line
    const add = (node, rule, detail) => {
      const line = lineOf(node.getStart(sf))
      cases.push({ file: path.relative(root, file), line: line + 1, rule, text: lines[line].trim().slice(0, 160), detail })
    }
    // A marker counts on the lines of the swallow itself, or on the line right
    // before when that line holds nothing but a comment (a trailing comment
    // belongs to the code it follows).
    const commentOnly = (i) => i >= 0 && /^\s*(\/\/|\/\*|\*)/.test(lines[i])
    const markedLines = (from, to) => MARKER.test(lines.slice(from, to + 1).join('\n')) ||
      (commentOnly(from - 1) && MARKER.test(lines[from - 1]))
    // The statement a chained .catch belongs to: up to the nearest block, but
    // never beyond a property, an array element or an arrow body, so one
    // marker covers one thing.
    const marked = (node) => {
      let st = node
      while (st.parent && !ts.isBlock(st.parent) && !ts.isSourceFile(st.parent) && !ts.isModuleBlock(st.parent) &&
             !ts.isCaseClause(st.parent) && !ts.isDefaultClause(st.parent) &&
             !ts.isObjectLiteralExpression(st.parent) && !ts.isArrayLiteralExpression(st.parent) &&
             !(ts.isArrowFunction(st.parent) && st.parent.body === st)) {
        st = st.parent
        if (ts.isPropertyAssignment(st)) break
      }
      return markedLines(lineOf(st.getStart(sf)), lineOf(node.getEnd()))
    }
    const visit = (node) => {
      if (ts.isTryStatement(node) && node.catchClause && silentBlock(node.catchClause.block)) {
        const w = anyCall(node.tryBlock, isWrite)
        if (w) {
          const c = node.catchClause
          // The marker may sit before the try, on the catch or inside it.
          const cs = lineOf(c.getStart(sf)), ts0 = lineOf(node.getStart(sf))
          if (!markedLines(ts0, ts0) && !markedLines(cs, lineOf(c.getEnd()))) {
            add(c, 'swallowed-error', `empty catch around a write (${calleeName(w)})`)
          }
        }
      }
      if (ts.isCallExpression(node) && ts.isPropertyAccessExpression(node.expression) && node.expression.name.text === 'catch' &&
          node.arguments.length === 1 && silentCallback(node.arguments[0])) {
        const recv = unwrap(node.expression.expression)
        const w = anyCall(recv, isWrite)
        const r = !w && anyCall(recv, isDbRead)
        const last = ts.isCallExpression(recv) ? calleeName(recv) : null
        const plainFetch = !w && !!anyCall(recv, (c) => calleeName(c) === 'fetch')
        const benign = !w && !r && (plainFetch || READS_OK.has(last) || (ts.isCallExpression(recv) && recv.expression.kind === ts.SyntaxKind.ImportKeyword))
        if (!benign && !marked(node)) {
          add(node.expression.name, 'swallowed-error', w ? `error thrown away on a write (${calleeName(w)})`
            : r ? 'error thrown away on a database read' : 'error thrown away on an async call')
        }
      }
      ts.forEachChild(node, visit)
    }
    visit(sf)
    mixedClock(sf, add)
  }
}
cases.sort((a, b) => a.file.localeCompare(b.file) || a.line - b.line)
process.stdout.write(JSON.stringify(cases) + '\n')
