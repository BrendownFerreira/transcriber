import assert from "node:assert/strict";
import test from "node:test";

import { localPath } from "../../transcriber/static/js/api.js";

const origin = "http://localhost:8000";

test("after the key, only an address of this app opens", () => {
  assert.equal(localPath("/jobs/1?view=editor", origin), "/jobs/1?view=editor");
  for (const next of [null, "", "//evil.example/x", "/\\evil.example", "/.//evil.example", "http://localhost:8000//evil.example", "https://evil.example", "javascript:alert(1)", "http://", "/key?next=/key"]) {
    assert.equal(localPath(next, origin), "/", String(next));
  }
});
