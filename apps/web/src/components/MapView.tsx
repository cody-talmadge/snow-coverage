import { useEffect, useRef } from "react";
import maplibregl from "maplibre-gl";
import { getMapStyle, MT_HOOD_CENTER, MT_HOOD_INITIAL_ZOOM } from "../lib/mapStyle";

type MapViewProps = {
  snowTileUrl: string | null;
  onInspect: (lat: number, lon: number) => void;
  onTileStatus?: (status: "loading" | "loaded" | "error") => void;
};

const SNOW_LAYER_OPACITY = 0.72;

type SnowLayerRef = {
  sourceId: string;
  layerId: string;
  url: string;
};

export function MapView({ snowTileUrl, onInspect, onTileStatus }: MapViewProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<maplibregl.Map | null>(null);
  const activeSnowRef = useRef<SnowLayerRef | null>(null);
  const pendingSnowRef = useRef<SnowLayerRef | null>(null);
  const sourceSequenceRef = useRef(0);

  useEffect(() => {
    if (!containerRef.current || mapRef.current) {
      return;
    }

    const map = new maplibregl.Map({
      container: containerRef.current,
      style: getMapStyle(),
      center: MT_HOOD_CENTER,
      zoom: MT_HOOD_INITIAL_ZOOM,
      attributionControl: false
    });

    const activatePendingSnow = () => {
      const pending = pendingSnowRef.current;
      if (!pending || !map.isSourceLoaded(pending.sourceId) || !map.getLayer(pending.layerId)) {
        return;
      }

      const previous = activeSnowRef.current;
      map.setPaintProperty(pending.layerId, "raster-opacity", SNOW_LAYER_OPACITY);
      activeSnowRef.current = pending;
      pendingSnowRef.current = null;
      if (previous) {
        removeSnowLayer(map, previous);
      }
      onTileStatus?.("loaded");
    };

    map.addControl(new maplibregl.NavigationControl({ visualizePitch: true }), "top-right");
    map.addControl(new maplibregl.AttributionControl({ compact: false }), "bottom-right");
    map.on("sourcedata", (event) => {
      const sourceEvent = event as maplibregl.MapSourceDataEvent;
      if (
        !pendingSnowRef.current &&
        sourceEvent.sourceId === activeSnowRef.current?.sourceId &&
        sourceEvent.isSourceLoaded
      ) {
        onTileStatus?.("loaded");
      }
    });
    map.on("idle", () => {
      // Wait for the replacement's visible tiles to finish loading before swapping.
      activatePendingSnow();
      const active = activeSnowRef.current;
      if (active && map.isSourceLoaded(active.sourceId)) {
        onTileStatus?.("loaded");
      }
    });
    map.on("error", (event) => {
      const sourceId = (event as { sourceId?: string }).sourceId;
      const pending = pendingSnowRef.current;
      if (pending && sourceId === pending.sourceId) {
        removeSnowLayer(map, pending);
        pendingSnowRef.current = null;
        onTileStatus?.(activeSnowRef.current ? "loaded" : "error");
      } else if (sourceId === activeSnowRef.current?.sourceId) {
        onTileStatus?.("error");
      }
    });
    map.on("click", (event) => {
      onInspect(event.lngLat.lat, event.lngLat.lng);
    });
    mapRef.current = map;

    return () => {
      activeSnowRef.current = null;
      pendingSnowRef.current = null;
      map.remove();
      mapRef.current = null;
    };
  }, [onInspect, onTileStatus]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map) {
      return;
    }

    let cancelled = false;
    const updateLayer = () => {
      if (cancelled) return;

      if (pendingSnowRef.current) {
        removeSnowLayer(map, pendingSnowRef.current);
        pendingSnowRef.current = null;
      }

      if (!snowTileUrl) {
        if (activeSnowRef.current) {
          removeSnowLayer(map, activeSnowRef.current);
          activeSnowRef.current = null;
        }
        onTileStatus?.("loaded");
        return;
      }

      if (activeSnowRef.current?.url === snowTileUrl) {
        onTileStatus?.("loaded");
        return;
      }

      sourceSequenceRef.current += 1;
      const sequence = sourceSequenceRef.current;
      const next: SnowLayerRef = {
        sourceId: `snow-depth-source-${sequence}`,
        layerId: `snow-depth-layer-${sequence}`,
        url: snowTileUrl
      };
      onTileStatus?.("loading");
      map.addSource(next.sourceId, {
        type: "raster",
        tiles: [snowTileUrl],
        tileSize: 256
      });
      map.addLayer({
        id: next.layerId,
        type: "raster",
        source: next.sourceId,
        paint: {
          "raster-opacity": activeSnowRef.current ? 0 : SNOW_LAYER_OPACITY,
          "raster-fade-duration": 0
        }
      });
      map.setPaintProperty(next.layerId, "raster-opacity-transition", { duration: 0, delay: 0 });

      if (activeSnowRef.current) {
        pendingSnowRef.current = next;
      } else {
        activeSnowRef.current = next;
      }
    };

    if (map.isStyleLoaded()) {
      updateLayer();
    } else {
      map.once("load", updateLayer);
    }
    return () => {
      cancelled = true;
    };
  }, [snowTileUrl, onTileStatus]);

  return <div ref={containerRef} data-testid="map-container" className="h-full w-full" />;
}

function removeSnowLayer(map: maplibregl.Map, layer: SnowLayerRef) {
  if (map.getLayer(layer.layerId)) {
    map.removeLayer(layer.layerId);
  }
  if (map.getSource(layer.sourceId)) {
    map.removeSource(layer.sourceId);
  }
}
