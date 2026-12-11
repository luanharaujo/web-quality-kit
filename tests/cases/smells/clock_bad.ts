export function direct() {
  const start = Date.now()
  return performance.now() - start
}
export function viaVariables() {
  const t0 = performance.now()
  const wall = new Date().getTime()
  return wall - t0
}
export function comparison(deadline: number) {
  return performance.now() > deadline + Date.now()
}
