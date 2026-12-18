import { existsSync, readFileSync } from "node:fs";
import { URL } from "node:url";
import { describe, expect, it } from "vitest";

describe("Cloudflare Pages routing", () => {
  it("leaves About eligible for the SPA fallback", () => {
    // A root 404 disables fallback; rewriting to /index.html redirects to /.
    expect(existsSync(new URL("../public/404.html", import.meta.url))).toBe(false);
    const redirects = new URL("../public/_redirects", import.meta.url);
    if (existsSync(redirects)) {
      expect(readFileSync(redirects, "utf8")).not.toMatch(/^\s*\/about\/?(?:\s|$)/m);
    }
  });
});
