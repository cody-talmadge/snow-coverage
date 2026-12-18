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

  it("shows only forecast depth and elevation", () => {
    render(<SnowInspectPopup state="ready" inspect={inspect} depthIn={0} onClose={vi.fn()} />);
    expect(screen.getByText("Depth")).toBeInTheDocument();
    expect(screen.getByText("0 in")).toBeInTheDocument();
    expect(screen.getByText("4,921 ft")).toBeInTheDocument();
    const row = screen.getByRole("button", { name: "Close point inspection" }).parentElement;
    expect(row).toHaveClass("snow-inspect-row");
    expect(row).toContainElement(screen.getByText("Depth"));
    expect(row).toContainElement(screen.getByText("Elevation"));
    expect(screen.getByText("Depth").closest("dl")).toHaveClass("snow-inspect-values-centered");
    expect(screen.queryByText(/45\.3000/)).not.toBeInTheDocument();
    expect(screen.queryByText(/Dec 7, 2026/)).not.toBeInTheDocument();
    expect(screen.queryByText("Model probability")).not.toBeInTheDocument();
    expect(screen.queryByText("Developer diagnostics")).not.toBeInTheDocument();
  });

  it("shows small positive depths without rounding them to zero", () => {
    render(<SnowInspectPopup state="ready" inspect={{ ...inspect, snowDepthIn: 0.04 }} onClose={vi.fn()} />);
    expect(screen.getByText("<0.1 in")).toBeInTheDocument();
  });

  it("keeps an empty ready view in loading state until values arrive", () => {
    render(<SnowInspectPopup state="ready" inspect={null} onClose={vi.fn()} />);
    expect(screen.getAllByText("Loading…")).toHaveLength(2);
    expect(screen.queryByText("Unavailable")).not.toBeInTheDocument();
  });

  it("announces unavailable and outside-coverage states, focuses close, and dismisses with Escape", () => {
    const onClose = vi.fn();
    const view = render(<SnowInspectPopup state="outside" inspect={null} onClose={onClose} />);
    expect(screen.getByText("This point is outside snow model coverage.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Close point inspection" })).toHaveFocus();
    fireEvent.keyDown(screen.getByRole("region", { name: "Point inspection" }), { key: "Escape" });
    expect(onClose).toHaveBeenCalledOnce();
    view.rerender(<SnowInspectPopup state="ready" inspect={{ ...inspect, snowDepthIn: null }} onClose={onClose} />);
    expect(screen.getByText("Unavailable")).toBeInTheDocument();
  });

  it("announces loading and recoverable request failure states", () => {
    const props = { inspect: null, onClose: vi.fn() };
    const view = render(<SnowInspectPopup {...props} state="loading" />);
    expect(screen.getByRole("status")).toHaveTextContent("Loading point values");
    const popup = screen.getByRole("region", { name: "Point inspection" });
    view.rerender(<SnowInspectPopup {...props} state="error" />);
    expect(screen.getByRole("alert")).toHaveTextContent("Point values could not be loaded");
    expect(screen.getByRole("region", { name: "Point inspection" })).toBe(popup);
    expect(screen.queryByText("Developer diagnostics")).not.toBeInTheDocument();
  });
});
