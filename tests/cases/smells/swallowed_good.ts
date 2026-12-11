// Good: handled, marked, or not a write. Nothing here may be flagged.
export async function a(env: any, id: string) {
  try {
    await env.DB.prepare('INSERT INTO items (id) VALUES (?)').bind(id).run()
  } catch (e) {
    console.error('insert failed', e)
    throw e
  }
}
export async function b(env: any, key: string) {
  // tolerant-read: a missing cache row only means a cold start
  const row = await env.DB.prepare('SELECT 1 FROM cache WHERE key = ?').bind(key).first().catch(() => null)
  return row
}
export async function c(res: Response) {
  return res.json().catch(() => null)
}
export function d(raw: string) {
  try {
    return JSON.parse(raw)
  } catch {}
  return null
}
export async function e(env: any, id: string) {
  await notifyCreated(id).catch((err: unknown) => console.error('notify failed', err))
}
export async function f(env: any, id: string) {
  try {
    await env.DB.prepare('DELETE FROM items WHERE id = ?').bind(id).run()
  } catch { // tolerant-read: the row may already be gone
  }
}
export async function g(url: string) {
  return fetch(url, { method: 'GET' }).catch(() => null)
}
export const re = (s: string) => { try { return /a/.exec(s) } catch {} return null }
export async function h(mod: string) {
  return import(mod).catch(() => null)
}
async function notifyCreated(_id: string) {}
