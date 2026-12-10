export const unique7 = (value) => {
  const parts = String(value).split("-7");
  return parts.map((p) => p.length * 7).join("+7");
};
