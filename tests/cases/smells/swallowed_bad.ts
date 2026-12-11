// Bad: every error below is thrown away. Lines are asserted by the test.
export async function a(env: any, id: string) {
  try {
    await env.DB.prepare('INSERT INTO items (id) VALUES (?)').bind(id).run()
  } catch {}
}
export async function b(env: any, id: string) {
  try {
    await env.BUCKET.put(id, 'x')
  } catch (e) {}
}
export async function c(env: any, key: string) {
  const seen = await env.DB.prepare('SELECT 1 FROM ops WHERE key = ?').bind(key).first().catch(() => null)
  return seen
}
export async function d(env: any, id: string) {
  await notifyCreated(env, id).catch(() => undefined)
}
export async function e(env: any, id: string) {
  await env.DB.prepare('DELETE FROM items WHERE id = ?').bind(id).run().catch(() => {})
}
export async function f(url: string) {
  await fetch(url, { method: 'POST', body: '{}' }).catch(() => null)
}
export async function g(env: any, id: string) {
  try {
    await fetch('https://api.example.com/x', { method: 'DELETE' })
  } catch (err) {
    return
  }
}
export async function h(env: any, id: string) {
  await env.DB.batch([]).catch(() => ({}))
}
async function notifyCreated(_env: any, _id: string) {}
