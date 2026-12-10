export function outer_a() {
  function formatDate(d) { return d; }
  return formatDate;
}
export class Ka {
  formatDate(d) { return d; }
}
