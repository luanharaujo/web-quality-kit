export function sameClock() {
  const start = performance.now()
  const wallStart = Date.now()
  return { ms: performance.now() - start, wall: Date.now() - wallStart }
}
export function origin() {
  return performance.timeOrigin + performance.now() - Date.now()
}
export function separate(expires: number) {
  const t0 = performance.now()
  const alive = Date.now() < expires
  return [performance.now() - t0, alive]
}
export function dateApi(iso: string) {
  return new Date(iso).getTime() - Date.now()
}
