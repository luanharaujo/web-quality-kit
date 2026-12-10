const assert = require("node:assert");
const { isAdult } = require("../src/rules.js");
assert.strictEqual(isAdult(18), true);
assert.strictEqual(isAdult(17), false);
assert.strictEqual(isAdult(30), true);
