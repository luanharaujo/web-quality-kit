// Marker scope. Lines are asserted by the test.
export async function multiLineTry(env: any) {
  // tolerant-read: the row may already be gone
  try {
    const id = 'x'
    await env.DB.prepare('DELETE FROM items WHERE id = ?').bind(id).run()
  } catch {}
}
export const handlers = {
  // tolerant-read: a cold cache is fine
  a: (env: any) => env.DB.prepare('SELECT 1').first().catch(() => null),
  c: (env: any) => env.DB.prepare('DELETE FROM t').run().catch(() => null),
}
export async function trailing(env: any) {
  await env.DB.prepare('SELECT 1').first().catch(() => null) // tolerant-read: ok
  await env.DB.prepare('DELETE FROM t').run().catch(() => null)
}
export async function codeBefore(env: any) {
  const x = 1; // tolerant-read: unrelated
  await env.DB.prepare('DELETE FROM t').run().catch(() => null)
  return x
}
