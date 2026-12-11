export function a() {
  const start = performance.now();
  return Date.now() - start;
}
export function b() {
  const t0 = Date.now();
  return performance.now() - t0;
}
export function c(deadline: number) {
  return performance.now() < Date.now() + deadline;
}
export function d() {
  const s = new Date().getTime();
  const e = performance.now();
  const x = e - s;
  return x;
}
export function e() {
  return Math.round(Date.now()) - Number(globalThis.performance.now());
}
