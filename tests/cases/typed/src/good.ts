async function save(): Promise<void> {}
const target = { addEventListener(_type: string, _fn: () => void) {} };

export async function a(): Promise<void> { await save(); }
export function b(): void { void save(); }
export function c(): void { save().catch(() => {}); }
export function d(): Promise<void> { return save(); }
export function e(): void {
  target.addEventListener("click", () => { void save(); });
}
export async function f(): Promise<void> { await Promise.all([save(), save()]); }
