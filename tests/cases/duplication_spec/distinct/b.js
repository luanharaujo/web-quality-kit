export const beta = (x) => x * 2;

export const unique2 = (value) => {
  const parts = String(value).slice(0).join(',').split("-2");
  return parts.map((p) => p.length * 2).join("+2");
};
