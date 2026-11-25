import { useEffect, useRef } from "react";
import maplibregl from "maplibre-gl";
import { getMapStyle, MT_HOOD_CENTER, MT_HOOD_INITIAL_ZOOM } from "../lib/mapStyle";

type MapViewProps = {
  snowTileUrl: string | null;
  onInspect: (lat: number, lon: number) => void;
};

const SNOW_SOURCE_ID = "snow-depth-raster";
const SNOW_LAYER_ID = "snow-depth-raster";

export function MapView({ snowTileUrl, onInspect }: MapViewProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<maplibregl.Map | null>(null);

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

    map.addControl(new maplibregl.NavigationControl({ visualizePitch: true }), "top-right");
    map.addControl(new maplibregl.AttributionControl({ compact: false }), "bottom-right");
    map.on("click", (event) => {
      onInspect(event.lngLat.lat, event.lngLat.lng);
    });
    mapRef.current = map;

    return () => {
      map.remove();
      mapRef.current = null;
    };
  }, [onInspect]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map) {
      return;
    }

    const updateLayer = () => {
      if (map.getLayer(SNOW_LAYER_ID)) {
        map.removeLayer(SNOW_LAYER_ID);
      }
      if (map.getSource(SNOW_SOURCE_ID)) {
        map.removeSource(SNOW_SOURCE_ID);
      }
      if (!snowTileUrl) {
        return;
      }
      map.addSource(SNOW_SOURCE_ID, {
        type: "raster",
        tiles: [snowTileUrl],
        tileSize: 256
      });
      map.addLayer({
        id: SNOW_LAYER_ID,
        type: "raster",
        source: SNOW_SOURCE_ID,
        paint: { "raster-opacity": 0.72 }
      });
    };

    if (map.isStyleLoaded()) {
      updateLayer();
    } else {
      map.once("load", updateLayer);
    }
  }, [snowTileUrl]);

  return <div ref={containerRef} data-testid="map-container" className="h-full w-full" />;
}
