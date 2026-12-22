import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { connectEternityX } from "../examples/eternityx.mjs";

const api = await connectEternityX(process.argv[2]);
const question = JSON.parse(readFileSync(0, "utf8"));
for (const fields of [{ mode: "cloud" }, { topic: "" }, { limit: true }, { query: "token=hidden" }])
  await assert.rejects(api.ask({ ...question, ...fields }), { code: "invalid_ask" });
const result = await api.ask(question);
assert.match(result.answer, /周三/);
assert.equal(result.sources[0].branch, question.branch);
