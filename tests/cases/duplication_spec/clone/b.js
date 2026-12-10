import { y } from './y.js';

export const unique2 = (value) => {
  const parts = String(value).split("-2");
  return parts.map((p) => p.length * 2).join("+2");
};

export function buildPrices(list, options) {
  const result = [];
  let total = 0;
  for (const entry of list) {
    if (entry.price > options.minimum && entry.stock > 0) {
      const discounted = entry.price * (1 - options.discount);
      result.push({ id: entry.id, label: entry.title.trim().toUpperCase(), price: discounted });
      total += discounted;
    }
  }
  result.sort((left, right) => left.price - right.price);
  return { rows: result, total, count: result.length };
}
