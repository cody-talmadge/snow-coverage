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

  it("shows only forecast depth and elevation by default, with diagnostics collapsed", () => {
    render(<SnowInspectPopup state="ready" inspect={inspect} depthIn={0} isForecast onClose={vi.fn()} />);
    expect(screen.getByText("Forecast depth")).toBeInTheDocument();
    expect(screen.getByText("0 in · no snow")).toBeInTheDocument();
    expect(screen.getByText("4,921 ft")).toBeInTheDocument();
    expect(screen.queryByText(/45\.3000/)).not.toBeInTheDocument();
    expect(screen.queryByText(/Dec 7, 2026/)).not.toBeInTheDocument();
    expect(screen.getByText("Model probability")).not.toBeVisible();
    expect(screen.getByText("Developer diagnostics").parentElement).not.toHaveAttribute("open");
    fireEvent.click(screen.getByText("Developer diagnostics"));
    expect(screen.getByText("Model probability")).toBeVisible();
  });

  it("announces unavailable and outside-coverage states, focuses close, and dismisses with Escape", () => {
    const onClose = vi.fn();
    const view = render(<SnowInspectPopup state="outside" inspect={null} isForecast={false} onClose={onClose} />);
    expect(screen.getByText("This point is outside snow model coverage.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Close point inspection" })).toHaveFocus();
    fireEvent.keyDown(screen.getByRole("region", { name: "Point inspection" }), { key: "Escape" });
    expect(onClose).toHaveBeenCalledOnce();
    view.rerender(<SnowInspectPopup state="ready" inspect={{ ...inspect, snowDepthIn: null }} isForecast={false} onClose={onClose} />);
    expect(screen.getByText("Unavailable")).toBeInTheDocument();
  });

  it("announces loading and recoverable request failure states", () => {
    const props = { inspect: null, isForecast: false, onClose: vi.fn() };
    const view = render(<SnowInspectPopup {...props} state="loading" />);
    expect(screen.getByRole("status")).toHaveTextContent("Loading point values");
    const popup = screen.getByRole("region", { name: "Point inspection" });
    view.rerender(<SnowInspectPopup {...props} state="error" />);
    expect(screen.getByRole("alert")).toHaveTextContent("Point values could not be loaded");
    expect(screen.getByRole("region", { name: "Point inspection" })).toBe(popup);
    expect(screen.getByText("Developer diagnostics").parentElement).not.toHaveAttribute("open");
  });
});
