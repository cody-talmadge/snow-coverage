import { describe, expect, it } from "vitest";
import { bandForPixel } from "./snowTileColor";

describe("snow tile colors", () => {
  it("matches color stops and intermediate shades to the depth bands", () => {
    const colors = [
      [159, 232, 243], [93, 193, 235], [68, 145, 228], [87, 103, 218],
      [132, 75, 203], [181, 57, 178], [208, 45, 130], [149, 31, 79]
    ];
    colors.forEach((color, index) => expect(bandForPixel([...color, 185])).toBe(index));
    expect(bandForPixel([126, 213, 239, 185])).toBe(0);
    expect(bandForPixel([179, 38, 105, 185])).toBe(6);
  });

  it("does not highlight transparent or unrelated colors", () => {
    expect(bandForPixel([159, 232, 243, 0])).toBeNull();
    expect(bandForPixel([0, 255, 0, 185])).toBeNull();
  });

  it("recognizes the capped color after canvas channel rounding", () => {
    expect(bandForPixel([149, 30, 79, 185])).toBe(7);
    expect(bandForPixel([149, 31, 79, 255])).toBe(7);
  });
});
