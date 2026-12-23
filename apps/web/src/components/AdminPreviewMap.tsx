import { useEffect, useRef } from "react";
import maplibregl from "maplibre-gl";
import { getMapStyle } from "../lib/mapStyle";
import { getInitialMapLocation } from "../lib/mapLocation";

export function AdminPreviewMap({ tileUrl, onInspect }: { tileUrl: string; onInspect: (lat: number, lon: number) => void }) {
  const container = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<maplibregl.Map | null>(null);
  const inspectRef = useRef(onInspect);
  inspectRef.current = onInspect;

  useEffect(() => {
    if (!container.current || mapRef.current) return;
    const initialLocation = getInitialMapLocation("");
    const map = new maplibregl.Map({
      container: container.current,
      style: getMapStyle(),
      center: initialLocation.center,
      zoom: initialLocation.zoom,
      attributionControl: false,
      transformRequest: (url) => url.includes("/api/admin/preview/tiles/")
        ? { url, credentials: "include" }
        : { url }
    });
    map.addControl(new maplibregl.NavigationControl({ visualizePitch: true }), "top-right");
    map.addControl(new maplibregl.AttributionControl({ compact: true }), "bottom-right");
    map.on("click", (event) => inspectRef.current(event.lngLat.lat, event.lngLat.lng));
    mapRef.current = map;
    return () => {
      map.remove();
      mapRef.current = null;
    };
  }, []);

  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    const applyPreview = () => {
      if (map.getLayer("admin-current-preview")) map.removeLayer("admin-current-preview");
      if (map.getSource("admin-current-preview")) map.removeSource("admin-current-preview");
      map.addSource("admin-current-preview", { type: "raster", tiles: [tileUrl], tileSize: 256 });
      map.addLayer({
        id: "admin-current-preview",
        type: "raster",
        source: "admin-current-preview",
        paint: { "raster-opacity": 0.78, "raster-resampling": "linear" }
      });
    };
    if (map.isStyleLoaded()) applyPreview();
    else map.once("load", applyPreview);
  }, [tileUrl]);

  return <div ref={container} className="h-64 w-full overflow-hidden rounded border border-stone-300" aria-label="Draft current snow preview map" />;
}
