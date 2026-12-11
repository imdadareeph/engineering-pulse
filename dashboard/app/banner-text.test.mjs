import assert from "node:assert/strict";
import test from "node:test";
import { remoteBannerText } from "./banner-text.mjs";

test("claude_cli lights the cloud banner", () => {
  const text = remoteBannerText({ remote_llm_enabled: true, llm_provider: "claude_cli" });
  assert.match(text, /claude_cli/);
  assert.match(text, /leaves this Mac/);
});

test("full-detail scopes are named on the banner", () => {
  const text = remoteBannerText({
    remote_llm_enabled: true,
    llm_provider: "openai",
    remote_full_scopes: ["svc-vault"],
  });
  assert.match(text, /Full detail is enabled for svc-vault/);
});

test("local providers do not render a banner", () => {
  assert.equal(remoteBannerText({ remote_llm_enabled: false, llm_provider: "ollama" }), null);
});
