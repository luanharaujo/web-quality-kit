const assert = require("node:assert");
const { isAdult } = require("../src/rules.js");
assert.strictEqual(isAdult(17), true); // fails without any mutation
