async function save(): Promise<void> {}
export function run(el: HTMLElement, items: number[]): void {
  save();
  el.addEventListener("click", async () => {
    await save();
  });
  items.forEach(async (i) => {
    await save();
    void i;
  });
  save().then(() => 1);
}
export async function f(): Promise<void> {
  await 5;
}
