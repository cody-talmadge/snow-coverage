import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";

const remove = vi.fn();
const addControl = vi.fn();
const addSource = vi.fn();
const addLayer = vi.fn();
const setPaintProperty = vi.fn();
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
      removeSource: vi.fn(),
      setPaintProperty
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
    setPaintProperty.mockClear();
    remove.mockClear();
    const modelMetadata = {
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
        };
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      const payload = url.endsWith("/api/forecast/latest")
        ? { available: false, status: "No forecast sequence has been published.", snapshots: [] }
        : modelMetadata;
      return { ok: true, json: async () => payload };
    }));
  });

  afterEach(() => {
    cleanup();
  });

  it("renders the Mt. Hood map and current no-data state", async () => {
    render(<App />);

    expect(screen.getByTestId("map-container")).toBeInTheDocument();
    expect(screen.getByText("Mt. Hood · Oregon")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Snow coverage" })).toBeInTheDocument();

    await waitFor(() => {
      expect(screen.getByText(/No current snow run is available yet/)).toBeInTheDocument();
      expect(screen.getByText("0–635 cm")).toBeInTheDocument();
    });
  });

  it("requests latest metadata from the backend", async () => {
    render(<App />);

    await waitFor(() => {
      expect(fetch).toHaveBeenCalledWith("/api/metadata/latest");
    });
  });

  it("adds the published modeled snow raster without legacy live adjustments", async () => {
    render(<App />);

    await waitFor(() => {
      expect(addSource).toHaveBeenCalledWith(expect.stringMatching(/^snow-depth-source-/), {
        type: "raster",
        tiles: [
          "/api/tiles/snow/modeled_depth/{z}/{x}/{y}.png"
        ],
        tileSize: 256
      });
      expect(addLayer).toHaveBeenCalledWith(expect.objectContaining({
        type: "raster",
        paint: expect.objectContaining({ "raster-opacity": 1 })
      }));
    });
  });
});
