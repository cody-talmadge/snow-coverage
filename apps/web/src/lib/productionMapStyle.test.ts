import { describe, expect, it } from "vitest";
import { getProductionMapStyleError } from "./productionMapStyle";

describe("getProductionMapStyleError", () => {
  it("requires a production style URL", () => {
    expect(getProductionMapStyleError(undefined)).toMatch(/required for production/);
    expect(getProductionMapStyleError("   ")).toMatch(/required for production/);
  });

  it("accepts an absolute HTTPS provider style URL", () => {
    expect(getProductionMapStyleError("https://maps.example/style.json?key=public-key")).toBeNull();
  });

  it("rejects insecure and relative style URLs", () => {
    expect(getProductionMapStyleError("http://maps.example/style.json")).toMatch(/HTTPS/);
    expect(getProductionMapStyleError("/style.json")).toMatch(/absolute HTTPS URL/);
  });
});
