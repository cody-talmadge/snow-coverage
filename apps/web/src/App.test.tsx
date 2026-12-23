import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";
import { sampleSnowTile } from "./lib/snowTileColor";

vi.mock("./lib/snowTileColor", () => ({
  sampleSnowTile: vi.fn(async () => 4),
  SNOW_TILE_SIZE: 512,
  SNOW_MAX_TILE_ZOOM: 11
}));

const remove = vi.fn();
const addControl = vi.fn();
const addSource = vi.fn();
const addLayer = vi.fn();
const setPaintProperty = vi.fn();
const getSource = vi.fn(() => undefined);
const getLayer = vi.fn(() => undefined);
const isStyleLoaded = vi.fn(() => true);
const flyTo = vi.fn();
const mapEvents: Record<string, (...args: unknown[]) => void> = {};
const on = vi.fn((event: string, callback: (...args: unknown[]) => void) => {
  mapEvents[event] = callback;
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
      isSourceLoaded: vi.fn(() => true),
      getZoom: vi.fn(() => 10),
      flyTo,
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
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("renders the Mt. Hood map and current no-data state", async () => {
    render(<App />);

    expect(screen.getByTestId("map-container")).toBeInTheDocument();
    const brandLink = screen.getByRole("link", { name: "Winter Terrain map" });
    expect(brandLink.querySelector("img")).toHaveAttribute("src", "/favicon.svg");
    expect(screen.getByRole("link", { name: "About" })).toHaveAttribute("href", "/about");
    expect(screen.queryByText("Mt. Hood · Oregon")).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Snow Depth Estimate" })).not.toBeInTheDocument();

    await waitFor(() => {
      expect(screen.getByText(/No current snow run is available yet/)).toBeInTheDocument();
    });
  });

  it("keeps the About link in sync with the map location", () => {
    window.history.replaceState(null, "", "/?view=1#9/45/-122");
    render(<App />);
    const link = screen.getByRole("link", { name: "About" });
    expect(link).toHaveAttribute("href", "/about?view=1#9/45/-122");
    act(() => {
      window.history.replaceState(null, "", "/?view=1#10/45.3/-121.7");
      window.dispatchEvent(new Event("snow-map-location-changed"));
    });
    expect(link).toHaveAttribute("href", "/about?view=1#10/45.3/-121.7");
    window.history.replaceState(null, "", "/");
  });

  it("requests latest metadata from the backend", async () => {
    render(<App />);

    await waitFor(() => {
      expect(fetch).toHaveBeenCalledWith("/api/metadata/latest");
    });
  });

  it("shows Admin only after Cloudflare access is verified", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      const payload = url.endsWith("/api/admin/access")
        ? { authenticated: true }
        : url.endsWith("/api/forecast/latest")
          ? { available: false, snapshots: [] }
          : { region: "Mt. Hood", modelVersion: "test", runTimestamp: null, sources: [] };
      return { ok: true, json: async () => payload };
    }));
    render(<App />);
    expect(await screen.findByRole("button", { name: "Admin" })).toHaveClass("top-[11rem]");
  });

  it("hides Admin when Cloudflare access is denied", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      if (String(input).endsWith("/api/admin/access")) return { ok: false, status: 403, json: async () => ({ detail: "Denied" }) };
      return { ok: true, json: async () => String(input).endsWith("/api/forecast/latest") ? { available: false, snapshots: [] } : { region: "Mt. Hood", modelVersion: "test", runTimestamp: null, sources: [] } };
    }));
    render(<App />);
    await waitFor(() => expect(fetch).toHaveBeenCalledWith("/api/admin/access", expect.anything()));
    expect(screen.queryByRole("button", { name: "Admin" })).not.toBeInTheDocument();
  });

  it("adds the published modeled snow raster without legacy live adjustments", async () => {
    render(<App />);

    await waitFor(() => {
      expect(addSource).toHaveBeenCalledWith(expect.stringMatching(/^snow-depth-source-/), {
        type: "raster",
        tiles: [
          "/api/tiles/snow/modeled_depth/{z}/{x}/{y}.png"
        ],
        tileSize: 512,
        maxzoom: 11
      });
      expect(addLayer).toHaveBeenCalledWith(expect.objectContaining({
        type: "raster",
        paint: expect.objectContaining({ "raster-opacity": 0.7 })
      }));
    });
    expect(screen.getByText("Snow depth (inches)")).toBeInTheDocument();
    expect(document.querySelector(".snow-legend-band span")).toHaveStyle({ backgroundColor: "#d8e8c8" });
    expect(document.querySelector(".snow-legend-band span i")).toHaveStyle({ opacity: "0.7" });
  });

  it("starts a report from an inspected point with that point preselected", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/api/inspect?")) return { ok: true, json: async () => ({ lat: 45.31, lon: -121.72, modelVersion: "test", runTimestamp: "2026-12-19T00:00:00Z", snowDepthIn: 3, terrain: { elevationM: 1000 } }) };
      return { ok: true, json: async () => url.endsWith("/api/forecast/latest") ? { available: false, snapshots: [] } : { region: "Mt. Hood", modelVersion: "test", runTimestamp: null, sources: [] } };
    }));
    render(<App />);
    await waitFor(() => expect(screen.getByRole("button", { name: "Report conditions" })).toBeInTheDocument());
    act(() => mapEvents.click({ lngLat: { lat: 45.31, lng: -121.72 } }));
    fireEvent.click(await screen.findByRole("button", { name: "Report conditions" }));
    expect(await screen.findByRole("dialog", { name: "Report conditions" })).toBeInTheDocument();
    expect(screen.getByText("Selected location 45.31000, -121.72000")).toBeInTheDocument();
  });

  it("uses the last map-selected location when reporting starts", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/api/inspect?")) return { ok: true, json: async () => ({ lat: 45.35, lon: -121.75, modelVersion: "test", runTimestamp: "2026-12-19T00:00:00Z", snowDepthIn: 3, terrain: { elevationM: 1000 } }) };
      return { ok: true, json: async () => url.endsWith("/api/forecast/latest") ? { available: false, snapshots: [] } : { region: "Mt. Hood", modelVersion: "test", runTimestamp: null, sources: [] } };
    }));
    render(<App />);
    act(() => mapEvents.click({ lngLat: { lat: 45.35, lng: -121.75 } }));
    fireEvent.click(await screen.findByRole("button", { name: "Close point inspection" }));
    fireEvent.click(await screen.findByRole("button", { name: "Report conditions" }));
    expect(await screen.findByRole("dialog", { name: "Report conditions" })).toBeInTheDocument();
    expect(screen.getByText("Selected location 45.35000, -121.75000")).toBeInTheDocument();
  });

  it("starts and cancels map selection, and opens a report at the next map click", async () => {
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: "Report conditions" }));
    expect(screen.getByText("Select the location where you observed conditions.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByText("Select the location where you observed conditions.")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Report conditions" }));
    act(() => mapEvents.click({ lngLat: { lat: 45.4, lng: -121.81 } }));
    expect(await screen.findByRole("dialog", { name: "Report conditions" })).toBeInTheDocument();
    expect(screen.getByText("Selected location 45.40000, -121.81000")).toBeInTheDocument();
  });

  it("updates the report location when the reporter clicks another map point", async () => {
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: "Report conditions" }));
    act(() => mapEvents.click({ lngLat: { lat: 45.4, lng: -121.81 } }));
    act(() => mapEvents.click({ lngLat: { lat: 45.47, lng: -121.89 } }));
    expect(screen.getByText("Selected location 45.47000, -121.89000")).toBeInTheDocument();
    expect(flyTo).toHaveBeenCalled();
  });

  it("shows Pacific valid times and lets the user step through forecast frames", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2026-12-07T08:00:00Z"));
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const payload = String(input).endsWith("/api/forecast/latest")
        ? { available: true, snapshots: [
          { step: 0, validTime: "2026-12-07T02:00:00Z", label: "Current", tileUrl: "/current" },
          { step: 1, validTime: "2026-12-07T14:00:00Z", label: "+12 hours", tileUrl: "/forecast" }
        ] }
        : { region: "Mt. Hood", modelVersion: "test", runTimestamp: "2026-12-07T02:00:00Z", sources: [], tileUrl: "/current" };
      return { ok: true, json: async () => payload };
    }));
    render(<App />);

    const slider = await screen.findByRole("slider", { name: "Snow coverage time" });
    await waitFor(() => expect(addSource).toHaveBeenCalledWith(expect.any(String), expect.objectContaining({ tiles: [expect.stringContaining("/forecast")] })));
    const forecastSourceCalls = () => addSource.mock.calls.filter((call) => (call[1] as { tiles: string[] }).tiles[0].includes("/forecast")).length;
    expect(forecastSourceCalls()).toBe(1);
    expect(slider).toHaveAttribute("aria-valuetext", expect.stringMatching(/6:00 PM PST/));
    fireEvent.click(screen.getByRole("button", { name: /Show.*6:00 AM PST/ }));
    expect(forecastSourceCalls()).toBe(2);
    expect(slider).toHaveAttribute("aria-valuetext", expect.stringMatching(/Forecast.*6:00 AM PST/));
    fireEvent.click(screen.getByRole("button", { name: /Show.*6:00 PM PST/ }));
    expect(slider).toHaveValue("0");
  });

  it("inspects the selected forecast frame at the clicked pin", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2026-12-07T08:00:00Z"));
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/api/forecast/latest")) return { ok: true, json: async () => ({ available: true, snapshots: [
        { step: 0, validTime: "2026-12-07T06:00:00Z", label: "SNODAS estimate", tileUrl: "/current" },
        { step: 1, validTime: "2026-12-07T18:00:00Z", label: "Forecast", tileUrl: "/forecast" }
      ] }) };
      if (url.includes("/api/forecast/inspect?")) return { ok: true, json: async () => ({ frameIndex: 1, validTime: "2026-12-07T18:00:00Z", snowDepthCm: 31.5, snowDepthIn: 12.4 }) };
      if (url.includes("/api/inspect?")) return { ok: true, json: async () => ({ lat: 45.3, lon: -121.7, cell: { row: 1, col: 2 }, modelVersion: "test", runTimestamp: "2026-12-07T06:00:00Z", binaryThreshold: 0.5, snowProbability: 0.8, snowBinary: 1, snowDepthIn: 8, baselineSnowDepthCm: 20, sweCm: 10, terrain: { elevationM: 1500 } }) };
      return { ok: true, json: async () => ({ region: "Mt. Hood", modelVersion: "test", runTimestamp: "2026-12-07T06:00:00Z", sources: [], tileUrl: "/current" }) };
    }));
    render(<App />);
    await screen.findByRole("slider", { name: "Snow coverage time" });
    act(() => mapEvents.click({ lngLat: { lat: 45.3, lng: -121.7 } }));
    expect(addSource).toHaveBeenCalledWith("selected-inspection-point", expect.objectContaining({
      type: "geojson",
      data: expect.objectContaining({ features: [expect.objectContaining({ geometry: { type: "Point", coordinates: [-121.7, 45.3] } })] })
    }));
    const popup = await screen.findByRole("region", { name: "Point inspection" });
    const controls = screen.getByRole("region", { name: "Snow map controls" });
    expect(popup.parentElement).toBe(controls);
    expect(controls.firstElementChild).toBe(popup);
    expect(await screen.findByText("8.0 in")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Show.*10:00 AM PST/ }));
    expect(await screen.findByText("12.4 in")).toBeInTheDocument();
    expect(fetch).toHaveBeenCalledWith("/api/forecast/inspect?frame=1&lat=45.3&lon=-121.7");
    expect(screen.queryByText("Dec 7, 2026")).not.toBeInTheDocument();
  });

  it("distinguishes the SNODAS snapshot from processing and discloses the weather gap", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2026-12-07T08:00:00Z"));
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const payload = String(input).endsWith("/api/forecast/latest")
        ? { available: true, sourceValidTime: "2026-12-07T06:00:00Z", weatherStartTime: "2026-12-08T01:00:00Z", frameIntervalHours: 12, gapAssumption: "Weather gap", snapshots: [
          { step: 0, validTime: "2026-12-07T06:00:00Z", label: "SNODAS estimate", tileUrl: "/current" },
          { step: 1, validTime: "2026-12-08T06:00:00Z", label: "+24 hours", tileUrl: "/forecast" }
        ] }
        : { region: "Mt. Hood", modelVersion: "test", runTimestamp: "2026-12-07T15:01:00Z", sources: [], tileUrl: "/current" };
      return { ok: true, json: async () => payload };
    }));
    render(<App />);
    const slider = await screen.findByRole("slider", { name: "Snow coverage time" });
    expect(slider).toHaveAttribute("aria-valuetext", expect.stringMatching(/SNODAS estimate.*10:00 PM PST/));
    fireEvent.click(screen.getByRole("button", { name: /Show.*10:00 AM PST/ }));
    expect(slider).toHaveAttribute("aria-valuetext", expect.stringMatching(/Unchanged SNODAS estimate.*10:00 AM PST/));
    fireEvent.click(screen.getByLabelText("About this map"));
    expect(screen.getByText(/held unchanged/i)).toBeInTheDocument();
    fireEvent.click(screen.getAllByRole("button", { name: /Show.*10:00 PM PST/ })[1]);
    expect(slider).toHaveAttribute("aria-valuetext", expect.stringMatching(/Forecast.*10:00 PM PST/));
  });

  it("keeps the published timeline visible when a publication refresh fails", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2026-12-07T08:00:00Z"));
    let forecastCalls = 0;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      if (String(input).endsWith("/api/forecast/latest")) {
        forecastCalls += 1;
        if (forecastCalls > 1) throw new Error("offline");
        return { ok: true, json: async () => ({ available: true, snapshots: [
          { step: 0, validTime: "2026-12-07T06:00:00Z", label: "SNODAS estimate", tileUrl: "/current" },
          { step: 1, validTime: "2026-12-07T18:00:00Z", label: "Forecast", tileUrl: "/forecast" }
        ] }) };
      }
      return { ok: true, json: async () => ({ region: "Mt. Hood", modelVersion: "test", runTimestamp: "2026-12-07T06:00:00Z", sources: [], tileUrl: "/current" }) };
    }));
    render(<App />);
    const slider = await screen.findByRole("slider", { name: "Snow coverage time" });
    fireEvent(window, new Event("snow-publication-updated"));
    await waitFor(() => expect(forecastCalls).toBe(2));
    expect(slider).toHaveValue("0");
    expect(slider).toHaveAttribute("aria-valuetext", expect.stringMatching(/Current estimate/));
  });

  it("keeps a chosen future valid time when a new run arrives during playback", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2026-12-07T08:00:00Z"));
    let forecastCalls = 0;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      if (String(input).endsWith("/api/forecast/latest")) {
        forecastCalls += 1;
        const run = forecastCalls > 1 ? "run-b" : "run-a";
        return { ok: true, json: async () => ({ available: true, currentRunTimestamp: run, snapshots: [
          { step: 0, validTime: "2026-12-07T06:00:00Z", label: "SNODAS estimate", tileUrl: `/${run}-current` },
          { step: 1, validTime: "2026-12-07T18:00:00Z", label: "Forecast", tileUrl: `/${run}-future` },
          { step: 2, validTime: "2026-12-08T06:00:00Z", label: "Forecast", tileUrl: `/${run}-later` }
        ] }) };
      }
      return { ok: true, json: async () => ({ region: "Mt. Hood", modelVersion: "test", runTimestamp: "2026-12-07T06:00:00Z", sources: [], tileUrl: "/current" }) };
    }));
    render(<App />);
    const slider = await screen.findByRole("slider", { name: "Snow coverage time" });
    fireEvent.click(screen.getByRole("button", { name: /Show.*10:00 AM PST/ }));
    expect(slider).toHaveValue("1");
    fireEvent.click(screen.getByRole("button", { name: "Play timeline" }));
    fireEvent(window, new Event("snow-publication-updated"));
    await waitFor(() => expect(forecastCalls).toBe(2));
    expect(slider).toHaveValue("1");
    expect(screen.getByRole("button", { name: "Pause timeline" })).toBeInTheDocument();
  });

  it("highlights the hovered depth range and clears it when the mouse leaves", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      const payload = url.endsWith("/api/forecast/latest")
          ? { available: false, snapshots: [] }
          : { region: "Mt. Hood", modelVersion: "test", runTimestamp: "2026-12-07T02:00:00Z", sources: [], tileUrl: "/current" };
      return { ok: true, json: async () => payload };
    }));
    render(<App />);
    await waitFor(() => expect(addSource).toHaveBeenCalled());
    const sourceId = addSource.mock.calls[0][0];
    act(() => {
      mapEvents.sourcedata({ sourceId, isSourceLoaded: true });
      mapEvents.mousemove({ lngLat: { lat: 45.4, lng: -121.7 } });
    });
    await waitFor(() => expect(screen.getByText("6–12").parentElement).toHaveClass("is-active"));
    expect(sampleSnowTile).toHaveBeenCalledWith(expect.stringContaining("/current"), 45.4, -121.7, 10);
    expect(fetch).not.toHaveBeenCalledWith(expect.stringContaining("/api/inspect?"), expect.anything());
    act(() => mapEvents.mouseout());
    expect(screen.getByText("6–12").parentElement).not.toHaveClass("is-active");
  });
});
