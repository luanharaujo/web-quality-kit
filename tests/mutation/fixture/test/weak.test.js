import test from "node:test";
import assert from "node:assert/strict";
import { shipping, isAdult } from "../src/weak.js";

test("shipping answers a number", () => {
  assert.ok(typeof shipping(1) === "number");
});

test("isAdult answers a boolean", () => {
  assert.ok(typeof isAdult(30) === "boolean");
});
