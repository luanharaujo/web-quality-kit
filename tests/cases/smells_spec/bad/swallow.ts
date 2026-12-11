export async function a(db: any) {
  try {
    await db.prepare("INSERT INTO t VALUES (1)").run();
  } catch {}
}
export async function b(db: any) {
  try {
    await db.prepare("DELETE FROM t").run();
  } catch (e) {
    // nothing
  }
}
export async function c(db: any) {
  try {
    await db.batch([db.prepare("x")]);
  } catch (e) {
    return null;
  }
}
export async function d(env: any) {
  try {
    await env.KV.put("k", "v");
  } catch (e) {
    return undefined;
  }
}
export async function e(db: any) {
  await db.prepare("INSERT INTO t VALUES (2)").run().catch(() => {});
}
export async function f(db: any) {
  await db.prepare("SELECT 1").first().catch(() => null);
}
export async function g(url: string) {
  await fetch(url, { method: "post", body: "x" }).catch(() => undefined);
}
export async function h(url: string) {
  try {
    await fetch(url, { method: "DELETE" });
  } catch {}
}
export async function i(env: any) {
  await env.BUCKET.delete("k").catch(function () { return []; });
}
export async function j(x: any) {
  await x.doSomething().catch(() => { return false; });
}
