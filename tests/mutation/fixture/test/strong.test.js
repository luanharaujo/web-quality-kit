import test from "node:test";
import assert from "node:assert/strict";
import { discount, label } from "../src/strong.js";

test("members get 10% off from 100", () => {
  assert.equal(discount(100, true), 90);
  assert.equal(discount(99, true), 99);
  assert.equal(discount(100, false), 100);
  assert.equal(discount(200, true), 180);
});

test("label", () => {
  assert.equal(label(-1), "negative");
  assert.equal(label(0), "other");
  assert.equal(label(5), "other");
});
