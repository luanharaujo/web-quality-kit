const now = Date.now()
export function shadowed(now: number) {
  return performance.now() - now
}
export function startTime() {
  const p0 = performance.now()
  const started = Date.now() - (performance.now() - p0)
  return started
}
export function durations() {
  const p0 = performance.now()
  const w0 = Date.now()
  const clientMs = performance.now() - p0
  const serverMs = Date.now() - w0
  return serverMs - clientMs
}
export function stillMixed(p0: number) {
  const w0 = Date.now()
  return w0 - p0 + performance.now()
}
