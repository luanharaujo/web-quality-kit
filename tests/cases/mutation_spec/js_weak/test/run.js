const assert = require("node:assert");
const { isAdult } = require("../src/rules.js");
assert.strictEqual(isAdult(30), true);
