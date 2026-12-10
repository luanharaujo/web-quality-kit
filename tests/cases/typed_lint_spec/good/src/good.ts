async function save(): Promise<number> { return 1; }
export async function run(el: HTMLElement): Promise<number> {
  await save();
  void save();
  save().catch(() => undefined);
  save().then(() => 1, () => 2);
  await Promise.all([save(), save()]);
  const f = () => { void save(); };
  f();
  el.addEventListener("click", () => { void save(); });
  return save();
}
