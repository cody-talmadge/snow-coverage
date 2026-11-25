import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";

const remove = vi.fn();
const addControl = vi.fn();
const addSource = vi.fn();
const addLayer = vi.fn();
const getSource = vi.fn(() => undefined);
const getLayer = vi.fn(() => undefined);
const isStyleLoaded = vi.fn(() => true);
const on = vi.fn((event: string, callback: (...args: unknown[]) => void) => {
  if (event === "load") {
    callback();
  }
});
const once = vi.fn();

vi.mock("maplibre-gl", () => ({
  default: {
    Map: vi.fn(() => ({
      addControl,
      addLayer,
      addSource,
      getLayer,
      getSource,
      isStyleLoaded,
      on,
      once,
      remove,
      removeLayer: vi.fn(),
      removeSource: vi.fn()
    })),
    NavigationControl: vi.fn(),
    AttributionControl: vi.fn()
  }
}));

describe("App", () => {
  beforeEach(() => {
    addControl.mockClear();
    addLayer.mockClear();
    addSource.mockClear();
    remove.mockClear();
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => ({
        ok: true,
        json: async () => ({
          region: "Mt. Hood pilot area",
          modelVersion: "not-run",
          runTimestamp: null,
          dataFreshness: "No model run yet",
          tileUrl: "/api/tiles/snow/{z}/{x}/{y}.png",
          snowLayers: [
            {
              id: "modeled_depth",
              displayName: "Modeled depth",
              units: "cm",
              valueRange: [0, 635],
              colorRamp: "snow_depth",
              tileUrl: "/api/tiles/snow/modeled_depth/{z}/{x}/{y}.png"
            },
            {
              id: "baseline_depth",
              displayName: "Baseline depth",
              units: "cm",
              valueRange: [0, 635],
              colorRamp: "snow_depth",
              tileUrl: "/api/tiles/snow/baseline_depth/{z}/{x}/{y}.png"
            }
          ],
          sources: []
        })
      }))
    );
  });

  afterEach(() => {
    cleanup();
  });

  it("renders the map shell, status, and modeled-depth legend", async () => {
    render(<App />);

    expect(screen.getByTestId("map-container")).toBeInTheDocument();
    expect(screen.getByTestId("status-panel")).toBeInTheDocument();
    expect(screen.getByTestId("legend")).toBeInTheDocument();
    expect(screen.queryByTestId("debug-layer-control")).not.toBeInTheDocument();
    expect(screen.queryByTestId("snow-layer-control")).not.toBeInTheDocument();
    expect(screen.getByText("Mt. Hood Snow Coverage")).toBeInTheDocument();

    await waitFor(() => {
      expect(screen.getByText("No model run yet")).toBeInTheDocument();
      expect(screen.getAllByText("Modeled depth").length).toBeGreaterThan(0);
      expect(screen.getByText("250+ in")).toBeInTheDocument();
    });
  });

  it("requests latest metadata from the backend", async () => {
    render(<App />);

    await waitFor(() => {
      expect(fetch).toHaveBeenCalledWith("/api/metadata/latest");
    });
  });

  it("adds the modeled snow raster layer without the local transport overlay", async () => {
    render(<App />);

    await waitFor(() => {
      expect(addSource).toHaveBeenCalledWith("snow-depth-raster", {
        type: "raster",
        tiles: [
          "/api/tiles/snow/modeled_depth/{z}/{x}/{y}.png?solarMeltIn=90&canopyMeltIn=90&elevationAdjustIn=200"
        ],
        tileSize: 256
      });
    });
    expect(addSource).not.toHaveBeenCalledWith(
      "transport-preview",
      expect.objectContaining({ type: "geojson" })
    );
  });
});
