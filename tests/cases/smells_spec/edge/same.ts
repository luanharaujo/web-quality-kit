export async function a(db: any) {
  await db.prepare("INSERT").run().catch(() => {});
  await db.prepare("INSERT").run().catch(() => {});
}
