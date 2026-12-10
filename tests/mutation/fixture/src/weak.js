// Rules whose test only checks that something comes back.
export function shipping(weightKg) {
  if (weightKg > 20) return 30;
  return 10;
}

export function isAdult(age) {
  return age >= 18;
}
