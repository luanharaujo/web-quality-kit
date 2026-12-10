async function save(): Promise<void> {}
export function onClick(): void {
  save(); // not covered by any tsconfig: typed rules are skipped here
}
