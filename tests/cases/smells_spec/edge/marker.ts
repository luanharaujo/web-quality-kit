export async function bare(db: any) {
  try {
    await db.prepare("INSERT").run();
  } catch {
    // tolerant-read:
  }
}
export async function bare2(db: any) {
  // tolerant-read:
  await db.prepare("INSERT").run().catch(() => {});
}
export async function far(db: any) {
  // tolerant-read: too far away to count

  const x = 1;
  try {
    await db.prepare("INSERT").run();
  } catch {}
}
