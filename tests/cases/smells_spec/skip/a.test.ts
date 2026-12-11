export async function a(db: any) {
  try { await db.prepare("x").run(); } catch {}
}
