import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { SnowInspectPopup } from "./SnowInspectPopup";
import type { SnowInspectResult } from "../lib/metadata";

const inspect: SnowInspectResult = {
  lat: 45.3, lon: -121.7, cell: { row: 2, col: 3 }, modelVersion: "test", runTimestamp: "2026-12-07T06:00:00Z",
  binaryThreshold: 0.5, snowProbability: 0.82, snowBinary: 1, snowDepthIn: 8.3, baselineSnowDepthCm: 20.3,
  sweCm: 14, terrain: { elevationM: 1500, northness: 0.2, solarExposure: 0.6, canopyPct: 30 }
};

describe("SnowInspectPopup", () => {
  afterEach(cleanup);

  it("leads with forecast depth, elevation, and Pacific valid time while keeping diagnostics collapsed", () => {
    render(<SnowInspectPopup coordinates={{ lat: 45.3, lon: -121.7 }} state="ready" inspect={inspect} depthIn={0} isForecast validTime="2026-12-07T18:00:00Z" onClose={vi.fn()} />);
    expect(screen.getByText("Forecast depth")).toBeInTheDocument();
    expect(screen.getByText("0 in · no snow")).toBeInTheDocument();
    expect(screen.getByText("4,921 ft")).toBeInTheDocument();
    expect(screen.getByText(/Dec 7, 2026, 10:00 AM PST/)).toBeInTheDocument();
    expect(screen.getByText("Model probability")).not.toBeVisible();
    expect(screen.getByText("Developer diagnostics").parentElement).not.toHaveAttribute("open");
    fireEvent.click(screen.getByText("Developer diagnostics"));
    expect(screen.getByText("Model probability")).toBeVisible();
  });

  it("announces unavailable and outside-coverage states, focuses close, and dismisses with Escape", () => {
    const onClose = vi.fn();
    const view = render(<SnowInspectPopup coordinates={{ lat: 45.3, lon: -121.7 }} state="outside" inspect={null} isForecast={false} validTime={null} onClose={onClose} />);
    expect(screen.getByText("This point is outside snow model coverage.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Close point inspection" })).toHaveFocus();
    fireEvent.keyDown(screen.getByRole("region", { name: "Point inspection" }), { key: "Escape" });
    expect(onClose).toHaveBeenCalledOnce();
    view.rerender(<SnowInspectPopup coordinates={{ lat: 45.3, lon: -121.7 }} state="ready" inspect={{ ...inspect, snowDepthIn: null }} isForecast={false} validTime={null} onClose={onClose} />);
    expect(screen.getByText("Unavailable")).toBeInTheDocument();
  });

  it("announces loading and recoverable request failure states", () => {
    const props = { coordinates: { lat: 45.3, lon: -121.7 }, inspect: null, isForecast: false, validTime: null, onClose: vi.fn() };
    const view = render(<SnowInspectPopup {...props} state="loading" />);
    expect(screen.getByRole("status")).toHaveTextContent("Loading point values");
    view.rerender(<SnowInspectPopup {...props} state="error" />);
    expect(screen.getByRole("alert")).toHaveTextContent("Point values could not be loaded");
    expect(screen.queryByText("Developer diagnostics")).not.toBeInTheDocument();
  });
});
