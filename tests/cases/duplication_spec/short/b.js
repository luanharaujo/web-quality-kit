export function s_b(v) {
  const a = v.first;
  const b = v.second;
  return a + b + "b";
}
export const shared = (q) => {
  const a = q.one;
  const b = q.two;
  return [a, b];
};
