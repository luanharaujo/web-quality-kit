// Rules that the tests check on both sides of every limit.
export function discount(total, isMember) {
  if (isMember && total >= 100) return total * 0.9;
  return total;
}

export function label(n) {
  return n < 0 ? "negative" : "other";
}
