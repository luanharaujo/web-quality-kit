export function outer_b() {
  function formatDate(d) { return d; }
  return formatDate;
}
export class Kb {
  formatDate(d) { return d; }
}
