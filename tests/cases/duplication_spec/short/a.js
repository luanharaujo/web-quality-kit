export function s_a(v) {
  const a = v.first;
  const b = v.second;
  return a + b + "a1";
}
export const shared = (q) => {
  const a = q.one;
  const b = q.two;
  return [a, b];
};
