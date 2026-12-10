async function save(): Promise<void> {}
const target = { addEventListener(_type: string, _fn: () => void) {} };

export function onClick(): void {
  save(); // floating
}

export function wire(): void {
  target.addEventListener("click", async () => { await save(); }); // misused
}

export async function notThenable(): Promise<void> {
  await 5; // await-thenable
}
