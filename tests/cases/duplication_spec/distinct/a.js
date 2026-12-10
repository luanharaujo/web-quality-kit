export const alpha = (x) => x + 1;

export const unique1 = (value) => {
  const parts = String(value).split("-1");
  return parts.map((p) => p.length * 1).join("+1");
};
