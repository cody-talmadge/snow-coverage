import { describe, expect, it } from "vitest";
import { selectTimelineFrames, type ForecastSnapshot } from "./metadata";

const frame = (step: number, validTime: string): ForecastSnapshot => ({ step, validTime, label: `frame ${step}`, tileUrl: `/frame-${step}` });

describe("selectTimelineFrames", () => {
  it("starts at the newest frame at or before the exact clock boundary and retains future IDs", () => {
    const result = selectTimelineFrames([
      frame(8, "2026-03-08T09:00:00Z"), frame(0, "2026-03-08T08:00:00Z"), frame(4, "2026-03-08T10:00:00Z")
    ], Date.parse("2026-03-08T09:00:00Z"));
    expect(result.frames.map((item) => item.step)).toEqual([8, 4]);
    expect(result.selectedIndex).toBe(0);
  });

  it("uses absolute instants across the DST transition", () => {
    const result = selectTimelineFrames([
      frame(1, "2026-11-01T08:30:00Z"), frame(2, "2026-11-01T09:30:00Z")
    ], Date.parse("2026-11-01T09:00:00Z"));
    expect(result.frames.map((item) => item.step)).toEqual([1, 2]);
  });

  it("returns the last estimate with expired status, or marks an all-future run", () => {
    const frames = [frame(0, "2025-12-29T00:00:00Z"), frame(1, "2025-12-30T12:00:00Z")];
    expect(selectTimelineFrames(frames, Date.parse("2026-01-02T00:00:00Z"))).toMatchObject({ frames: [], expired: frames[1], allFuture: false });
    expect(selectTimelineFrames(frames, Date.parse("2025-12-28T00:00:00Z"))).toMatchObject({ frames: [], expired: frames[1], allFuture: true });
  });

  it("expires the last estimate at the published frame interval", () => {
    const published = [frame(4, "2026-04-01T00:00:00Z")];
    expect(selectTimelineFrames(published, Date.parse("2026-04-01T11:59:59Z"), 12).frames).toEqual(published);
    expect(selectTimelineFrames(published, Date.parse("2026-04-01T12:00:00Z"), 12)).toMatchObject({ frames: [], expired: published[0] });
  });

  it("handles missing or invalid forecast times without inventing a frame", () => {
    expect(selectTimelineFrames([frame(1, "bad")], Date.now())).toMatchObject({ frames: [], expired: null, allFuture: false });
  });
});
