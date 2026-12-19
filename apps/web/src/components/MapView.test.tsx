import { act, cleanup, render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mapState = vi.hoisted(() => ({
  events: {} as Record<string, (event?: unknown) => void>,
  loadedSources: new Set<string>(),
  layers: new Set<string>(),
  sources: [] as Array<{ sourceId: string; tiles: string[] }>,
  addSource: vi.fn(),
  addLayer: vi.fn(),
  setPaintProperty: vi.fn()
}));

vi.mock("maplibre-gl", () => ({
  default: {
    Map: vi.fn(() => ({
      addControl: vi.fn(),
      addSource: (sourceId: string, source: { tiles: string[] }) => {
        mapState.sources.push({ sourceId, tiles: source.tiles });
        mapState.addSource(sourceId, source);
      },
      addLayer: (layer: { id: string }) => {
        mapState.layers.add(layer.id);
        mapState.addLayer(layer);
      },
      getLayer: (layerId: string) => mapState.layers.has(layerId),
      getSource: () => undefined,
      isStyleLoaded: () => true,
      isSourceLoaded: (sourceId: string) => mapState.loadedSources.has(sourceId),
      on: (event: string, callback: (event?: unknown) => void) => { mapState.events[event] = callback; },
      once: vi.fn(),
      remove: vi.fn(),
      removeLayer: (layerId: string) => { mapState.layers.delete(layerId); },
      removeSource: vi.fn(),
      setPaintProperty: mapState.setPaintProperty
    })),
    NavigationControl: vi.fn(),
    AttributionControl: vi.fn()
  }
}));

import { MapView } from "./MapView";

describe("MapView frame switching", () => {
  beforeEach(() => {
    mapState.events = {};
    mapState.loadedSources.clear();
    mapState.layers.clear();
    mapState.sources = [];
    mapState.addSource.mockClear();
    mapState.addLayer.mockClear();
    mapState.setPaintProperty.mockClear();
  });

  afterEach(cleanup);

  it("does not report the old frame loaded while a replacement is pending", () => {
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

    act(() => mapState.events.idle?.());

    expect(onTileStatus).toHaveBeenLastCalledWith("loading");
  });
});
