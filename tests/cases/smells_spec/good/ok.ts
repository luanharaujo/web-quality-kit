export async function a(db: any) {
  try {
    await db.prepare("INSERT").run();
  } catch (e) {
    console.error(e);
  }
}
export async function b(db: any) {
  try {
    await db.prepare("INSERT").run();
  } catch (e) {
    throw e;
  }
}
export async function c(db: any) {
  try {
    await db.prepare("INSERT").run();
  } catch (e) {
    return { ok: false };
  }
}
export function d(s: string) {
  try {
    return JSON.parse(s);
  } catch {}
  try { /a/.exec(s); } catch (e) {}
}
export async function e(r: Response, url: string) {
  const j = await r.json().catch(() => null);
  const t = await r.text().catch(() => "");
  const m = await import("./x").catch(() => null);
  const g = await fetch(url).catch(() => null);
  const p = await fetch(url, { method: "GET" }).catch(() => null);
  return [j, t, m, g, p];
}
export async function f(db: any) {
  try {
    await db.prepare("INSERT").run();
  } catch {
    // tolerant-read: best effort cache warmup
  }
  // tolerant-read: the log table may be missing
  await db.prepare("INSERT log").run().catch(() => {});
}
export function clocks() {
  const t0 = performance.now();
  const w0 = Date.now();
  const iso = new Date("2026-01-01").getTime();
  const x = performance.now() - t0;
  const y = Date.now() - w0;
  const z = Date.now() - iso;
  const abs = performance.timeOrigin + performance.now() - Date.now();
  return [x, y, z, abs, new Date(w0).getTime() - Date.now()];
}
