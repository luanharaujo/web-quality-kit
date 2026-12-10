import { x } from './x.js';

export function computeOffers(items, options) {
  const result = [];
  let total = 0;
  for (const entry of items) {
    if (entry.price > options.minimum && entry.stock > 0) {
      const discounted = entry.price * (1 - options.discount);
      result.push({ id: entry.id, label: entry.title.trim().toUpperCase(), price: discounted });
      total += discounted;
    }
  }
  result.sort((left, right) => left.price - right.price);
  return { rows: result, total, count: result.length };
}

export const unique1 = (value) => {
  const parts = String(value).split("-1");
  return parts.map((p) => p.length * 1).join("+1");
};
