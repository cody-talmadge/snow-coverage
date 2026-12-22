import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mapState = vi.hoisted(() => ({
  events: {} as Record<string, (event?: unknown) => void>,
  loadedSources: new Set<string>(),
  layers: new Set<string>(),
  removedSources: new Set<string>(),
  sources: [] as Array<{ sourceId: string; spec: Record<string, unknown> }>,
  addSource: vi.fn(),
  addLayer: vi.fn(),
  setPaintProperty: vi.fn(),
  setStyle: vi.fn(),
  attributionControl: vi.fn()
}));

vi.mock("../lib/config", () => ({ MAP_STYLE_URL: "https://provider.example/style.json" }));

vi.mock("maplibre-gl", () => ({
  default: {
    Map: vi.fn(() => ({
      addControl: vi.fn(),
      addSource: (sourceId: string, source: Record<string, unknown>) => {
        mapState.sources.push({ sourceId, spec: source });
        mapState.addSource(sourceId, source);
      },
      addLayer: (layer: { id: string }, beforeId?: string) => {
        mapState.layers.add(layer.id);
        mapState.addLayer(layer, beforeId);
      },
      getLayer: (layerId: string) => mapState.layers.has(layerId) || ["cablecar", "cablecar-dash"].includes(layerId),
      getSource: (sourceId: string) => mapState.sources.some((source) => source.sourceId === sourceId),
      getStyle: () => ({
        sources: { openmaptiles: {} },
        layers: [
          { id: "cablecar", type: "line" },
          { id: "cablecar-dash", type: "line" },
          { id: "outdoors-trails", type: "line" },
          { id: "outdoors-labels", type: "symbol" }
        ]
      }),
      isStyleLoaded: () => true,
      isSourceLoaded: (sourceId: string) => mapState.loadedSources.has(sourceId),
      on: (event: string, callback: (event?: unknown) => void) => { mapState.events[event] = callback; },
      once: vi.fn(),
      remove: vi.fn(),
      removeLayer: (layerId: string) => { mapState.layers.delete(layerId); },
      removeSource: (sourceId: string) => {
        mapState.removedSources.add(sourceId);
        mapState.sources = mapState.sources.filter((source) => source.sourceId !== sourceId);
      },
      setStyle: mapState.setStyle,
      setPaintProperty: mapState.setPaintProperty
    })),
    NavigationControl: vi.fn(),
    AttributionControl: mapState.attributionControl
  }
}));

import { MapView } from "./MapView";

describe("MapView frame switching", () => {
  beforeEach(() => {
    mapState.events = {};
    mapState.loadedSources.clear();
    mapState.layers.clear();
    mapState.removedSources.clear();
    mapState.sources = [];
    mapState.addSource.mockClear();
    mapState.addLayer.mockClear();
    mapState.setPaintProperty.mockClear();
    mapState.setStyle.mockClear();
    mapState.attributionControl.mockClear();
  });

  afterEach(cleanup);

  it("keeps the previous frame visible until the selected frame loads", () => {
    const onTileStatus = vi.fn();
    const onInspect = vi.fn();
    const onHover = vi.fn();
    const view = render(
      <MapView snowTileUrl="frame-a" nextSnowTileUrl={null} onInspect={onInspect} onHover={onHover} onTileStatus={onTileStatus} />
    );
    const firstSourceId = mapState.sources[0].sourceId;
    mapState.loadedSources.add(firstSourceId);
    act(() => mapState.events.idle?.());
    expect(onTileStatus).toHaveBeenLastCalledWith("loaded");

    view.rerender(
      <MapView snowTileUrl="frame-b" nextSnowTileUrl={null} onInspect={onInspect} onHover={onHover} onTileStatus={onTileStatus} />
    );
    expect(onTileStatus).toHaveBeenLastCalledWith("loading");
    expect(mapState.removedSources).not.toContain(firstSourceId);

    act(() => {
      mapState.events.sourcedata?.({ sourceId: firstSourceId, isSourceLoaded: true });
      mapState.events.idle?.();
    });

    expect(onTileStatus).toHaveBeenLastCalledWith("loading");

    const selectedSourceId = mapState.sources[mapState.sources.length - 1]?.sourceId;
    expect(selectedSourceId).toBeDefined();
    mapState.loadedSources.add(selectedSourceId!);
    act(() => mapState.events.sourcedata?.({ sourceId: selectedSourceId, isSourceLoaded: true }));
    expect(onTileStatus).toHaveBeenLastCalledWith("loaded");
    expect(mapState.removedSources).toContain(firstSourceId);
    expect(mapState.setPaintProperty).toHaveBeenCalledWith(expect.stringContaining("snow-depth-layer"), "raster-opacity", 0.7);
  });

  it("shows a plain fallback when the configured basemap fails and keeps full attribution", () => {
    render(<MapView snowTileUrl={null} onInspect={vi.fn()} onHover={vi.fn()} />);

    expect(mapState.attributionControl).toHaveBeenCalledWith({ compact: false });
    expect(screen.getByTestId("map-container")).toHaveClass("public-map");

    act(() => mapState.events.error?.({ error: new Error("style request failed") }));

    expect(mapState.setStyle).toHaveBeenCalledWith(expect.objectContaining({ version: 8, sources: {} }));
    expect(screen.getByRole("alert")).toHaveTextContent("Basemap unavailable");
    expect(screen.getByRole("button", { name: "Reload map" })).toBeInTheDocument();
  });

  it("adds hillshade beneath Outdoors linework and the ski data overlay below labels", () => {
    render(<MapView snowTileUrl={null} onInspect={vi.fn()} onHover={vi.fn()} />);

    act(() => mapState.events["style.load"]?.());

    const terrain = mapState.sources.find((source) => source.sourceId === "stadia-terrain-dem");
    expect(terrain?.spec).toMatchObject({
      type: "raster-dem",
      tiles: ["https://tiles.stadiamaps.com/data/terrarium/{z}/{x}/{y}.png"],
      encoding: "terrarium"
    });
    expect(mapState.addLayer).toHaveBeenCalledWith(
      expect.objectContaining({ id: "stadia-terrain-hillshade", type: "hillshade", source: "stadia-terrain-dem" }),
      "cablecar"
    );
    expect(mapState.setPaintProperty).toHaveBeenCalledWith("cablecar", "line-color", "#34434d");
    expect(mapState.setPaintProperty).toHaveBeenCalledWith("cablecar", "line-width", 2.5);
    expect(mapState.setPaintProperty).toHaveBeenCalledWith("cablecar-dash", "line-color", "#fff7e8");
    expect(mapState.setPaintProperty).toHaveBeenCalledWith("cablecar-dash", "line-width", 1.2);
    const skiOverlay = mapState.sources.find((source) => source.sourceId === "opensnowmap-ski-overlay");
    expect(skiOverlay?.spec).toMatchObject({
      type: "raster",
      tiles: ["https://tiles.opensnowmap.org/pistes/{z}/{x}/{y}.png"]
    });
    expect(mapState.addLayer).toHaveBeenCalledWith(
      expect.objectContaining({ id: "opensnowmap-ski-overlay", type: "raster", source: "opensnowmap-ski-overlay" }),
      "outdoors-labels"
    );
  });
});
