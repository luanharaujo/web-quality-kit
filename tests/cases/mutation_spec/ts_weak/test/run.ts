import assert from "node:assert";
import { isAdult } from "../src/rules.ts";
assert.strictEqual(isAdult(30), true);
