import { useEffect, useLayoutEffect, useRef, useState } from "react";
import maplibregl from "maplibre-gl";
import { MAP_STYLE_URL } from "../lib/config";
import { getMapStyle, SNOW_OVERLAY_OPACITY, UNAVAILABLE_STYLE } from "../lib/mapStyle";
import { formatMapLocation, getInitialMapLocation, parseMapLocation } from "../lib/mapLocation";
import { accuracyCircle, getLocationAccuracyMessage, getLocationFailureMessage, requestDevicePosition } from "../lib/deviceLocation";
import { SNOW_MAX_TILE_ZOOM, SNOW_TILE_SIZE } from "../lib/snowTileColor";

type MapViewProps = {
  snowTileUrl: string | null;
  nextSnowTileUrl?: string | null;
  onInspect: (lat: number, lon: number) => void;
  onHover: (location: { lat: number; lon: number; zoom: number } | null) => void;
  onTileStatus?: (status: "loading" | "loaded" | "error") => void;
  reportSelection?: boolean;
  reportLocation?: { lat: number; lon: number } | null;
  onReportLocation?: (lat: number, lon: number) => void;
};

const LOCATION_SOURCE = "device-location";
const LOCATION_POINT = "device-location-point";
const LOCATION_ACCURACY = "device-location-accuracy";
const TERRAIN_SOURCE = "stadia-terrain-dem";
const TERRAIN_HILLSHADE_LAYER = "stadia-terrain-hillshade";
const OPENSNOWMAP_SOURCE = "opensnowmap-ski-overlay";
const OPENSNOWMAP_LAYER = "opensnowmap-ski-overlay";
const INSPECT_POINT_SOURCE = "selected-inspection-point";
const INSPECT_POINT_HALO = "selected-inspection-point-halo";
const INSPECT_POINT_CENTER = "selected-inspection-point-center";

type SnowLayerRef = {
  sourceId: string;
  layerId: string;
  url: string;
};

export function MapView({ snowTileUrl, nextSnowTileUrl, onInspect, onHover, onTileStatus, reportSelection = false, reportLocation, onReportLocation }: MapViewProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<maplibregl.Map | null>(null);
  const requestedSnowUrlRef = useRef(snowTileUrl);
  const requestedNextSnowUrlRef = useRef(nextSnowTileUrl);
  const appliedSnowUrlRef = useRef(snowTileUrl);
  requestedSnowUrlRef.current = snowTileUrl;
  requestedNextSnowUrlRef.current = nextSnowTileUrl;
  const activeSnowRef = useRef<SnowLayerRef | null>(null);
  const pendingSnowRef = useRef<SnowLayerRef | null>(null);
  const preloadedSnowRef = useRef<SnowLayerRef | null>(null);
  const failedSourcesRef = useRef(new Set<string>());
  const sourceSequenceRef = useRef(0);
  const suppressNextUrlSyncRef = useRef(false);
  const locateMeRef = useRef<() => void>(() => {});
  const dismissLocationMessageRef = useRef<() => void>(() => {});
  const reportSelectionRef = useRef(reportSelection);
  const onReportLocationRef = useRef(onReportLocation);
  const [locationMessage, setLocationMessage] = useState("");
  const [shareMessage, setShareMessage] = useState("");
  const [basemapUnavailable, setBasemapUnavailable] = useState(false);
  reportSelectionRef.current = reportSelection;
  onReportLocationRef.current = onReportLocation;

  useLayoutEffect(() => {
    if (appliedSnowUrlRef.current === snowTileUrl) return;
    appliedSnowUrlRef.current = snowTileUrl;

    const map = mapRef.current;
    const oldLoads = [pendingSnowRef.current, preloadedSnowRef.current];
    if (map) {
      for (const layer of new Set(oldLoads.filter((item): item is SnowLayerRef => item !== null))) {
        removeSnowLayer(map, layer);
        failedSourcesRef.current.delete(layer.sourceId);
      }
    }
    pendingSnowRef.current = null;
    preloadedSnowRef.current = null;
    if (!snowTileUrl && activeSnowRef.current) {
      if (map) removeSnowLayer(map, activeSnowRef.current);
      failedSourcesRef.current.delete(activeSnowRef.current.sourceId);
      activeSnowRef.current = null;
    }
    onTileStatus?.(snowTileUrl ? "loading" : "loaded");
  }, [snowTileUrl, onTileStatus]);

  useEffect(() => {
    if (!locationMessage) return;

    const timeout = window.setTimeout(() => setLocationMessage(""), 15_000);
    return () => window.clearTimeout(timeout);
  }, [locationMessage]);

  useEffect(() => {
    if (!shareMessage) return;
    const timeout = window.setTimeout(() => setShareMessage(""), 3_000);
    return () => window.clearTimeout(timeout);
  }, [shareMessage]);

  useEffect(() => {
    if (!containerRef.current || mapRef.current) {
      return;
    }

    const initialLocation = getInitialMapLocation(window.location.hash);
    const map = new maplibregl.Map({
      container: containerRef.current,
      style: getMapStyle(),
      center: initialLocation.center,
      zoom: initialLocation.zoom,
      attributionControl: false
    });
    const failedSources = failedSourcesRef.current;
    let styleLoaded = false;
    let fallbackApplied = false;

    const activatePendingSnow = () => {
      const pending = pendingSnowRef.current;
      if (pending && pending.url !== requestedSnowUrlRef.current) {
        removeSnowLayer(map, pending);
        pendingSnowRef.current = null;
        return;
      }
      if (!pending || !map.isSourceLoaded(pending.sourceId) || !map.getLayer(pending.layerId)) {
        return;
      }

      const previous = activeSnowRef.current;
      map.setPaintProperty(pending.layerId, "raster-opacity", SNOW_OVERLAY_OPACITY);
      activeSnowRef.current = pending;
      pendingSnowRef.current = null;
      if (previous) {
        removeSnowLayer(map, previous);
      }
      onTileStatus?.("loaded");
    };

    map.addControl(new maplibregl.NavigationControl(), "top-right");
    const locationControl: maplibregl.IControl = {
      onAdd() {
        const container = document.createElement("div");
        container.className = "maplibregl-ctrl maplibregl-ctrl-group";
        const button = document.createElement("button");
        button.type = "button";
        button.className = "location-control-button";
        button.setAttribute("aria-label", "Locate me");
        button.setAttribute("title", "Locate me");
        button.innerHTML = '<svg class="location-control-icon" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="7.5" fill="none" stroke="currentColor" stroke-width="2"/><circle cx="12" cy="12" r="2.5" fill="currentColor"/><path d="M12 1v3M12 20v3M1 12h3M20 12h3" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>';
        button.addEventListener("click", () => locateMeRef.current());
        container.appendChild(button);
        return container;
      },
      onRemove() {}
    };
    map.addControl(locationControl, "top-right");
    const shareControl: maplibregl.IControl = {
      onAdd() {
        const container = document.createElement("div");
        container.className = "maplibregl-ctrl maplibregl-ctrl-group";
        const button = document.createElement("button");
        button.type = "button";
        button.className = "share-control-button";
        button.setAttribute("aria-label", "Copy link to this map location");
        button.setAttribute("title", "Copy link to this map location");
        button.innerHTML = '<svg class="share-control-icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M10 13a5 5 0 0 0 7.07 0l3-3A5 5 0 0 0 13 2.93l-1.72 1.72M14 11a5 5 0 0 0-7.07 0l-3 3A5 5 0 0 0 11 21.07l1.72-1.72" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>';
        button.addEventListener("click", () => {
          void copyCurrentUrlToClipboard().then((copied) => {
            setShareMessage(copied ? "Link copied" : "Could not copy link");
          });
        });
        container.appendChild(button);
        return container;
      },
      onRemove() {}
    };
    map.addControl(shareControl, "top-right");
    map.addControl(new maplibregl.AttributionControl({ compact: false }), "bottom-right");
    map.on("style.load", () => {
      styleLoaded = true;
      addStadiaTerrainHillshade(map);
      emphasizeStadiaCableCars(map);
      addOpenSnowMapSkiOverlay(map);
    });
    map.on("sourcedata", (event) => {
      const sourceEvent = event as maplibregl.MapSourceDataEvent;
      const active = activeSnowRef.current;
      if (sourceEvent.sourceId === pendingSnowRef.current?.sourceId && sourceEvent.isSourceLoaded) {
        activatePendingSnow();
      }
      if (
        !pendingSnowRef.current &&
        active && sourceEvent.sourceId === active.sourceId &&
        active.url === requestedSnowUrlRef.current &&
        sourceEvent.isSourceLoaded && !failedSourcesRef.current.has(sourceEvent.sourceId)
      ) {
        onTileStatus?.("loaded");
      }
    });
    map.on("idle", () => {
      // Wait for the replacement's visible tiles to finish loading before swapping.
      activatePendingSnow();
      const active = activeSnowRef.current;
      if (
        !pendingSnowRef.current && active?.url === requestedSnowUrlRef.current &&
        !failedSourcesRef.current.has(active.sourceId) && map.isSourceLoaded(active.sourceId)
      ) {
        onTileStatus?.("loaded");
      }
    });
    map.on("error", (event) => {
      if (MAP_STYLE_URL && !styleLoaded && !fallbackApplied) {
        fallbackApplied = true;
        setBasemapUnavailable(true);
        map.setStyle(UNAVAILABLE_STYLE);
        return;
      }
      const sourceId = (event as { sourceId?: string }).sourceId;
      if (sourceId) failedSourcesRef.current.add(sourceId);
      const pending = pendingSnowRef.current;
      const active = activeSnowRef.current;
      if (pending && sourceId === pending.sourceId) {
        removeSnowLayer(map, pending);
        pendingSnowRef.current = null;
        if (pending.url === requestedSnowUrlRef.current) onTileStatus?.("error");
      } else if (
        !pending && active && sourceId === active.sourceId && active.url === requestedSnowUrlRef.current
      ) {
        onTileStatus?.("error");
      } else if (preloadedSnowRef.current && sourceId === preloadedSnowRef.current.sourceId) {
        removeSnowLayer(map, preloadedSnowRef.current);
        preloadedSnowRef.current = null;
      }
    });
    map.on("movestart", () => {
      dismissLocationMessageRef.current();
    });
    map.on("click", (event) => {
      dismissLocationMessageRef.current();
      if (reportSelectionRef.current) {
        showInspectionPoint(map, event.lngLat.lat, event.lngLat.lng);
        onReportLocationRef.current?.(event.lngLat.lat, event.lngLat.lng);
        return;
      }
      showInspectionPoint(map, event.lngLat.lat, event.lngLat.lng);
      onInspect(event.lngLat.lat, event.lngLat.lng);
    });
    map.on("mousemove", (event) => {
      onHover({ lat: event.lngLat.lat, lon: event.lngLat.lng, zoom: map.getZoom() });
    });
    map.on("mouseout", () => onHover(null));
    map.on("moveend", () => {
      const center = map.getCenter();
      const hash = formatMapLocation(map.getZoom(), center.lat, center.lng);
      if (suppressNextUrlSyncRef.current) {
        suppressNextUrlSyncRef.current = false;
      } else if (window.location.hash !== hash) {
        window.history.replaceState(window.history.state, "", `${window.location.pathname}${window.location.search}${hash}`);
        window.dispatchEvent(new Event("snow-map-location-changed"));
      }
    });
    const syncMapFromHash = () => {
      const location = parseMapLocation(window.location.hash);
      if (location) map.jumpTo({ center: location.center, zoom: location.zoom });
    };
    window.addEventListener("hashchange", syncMapFromHash);
    mapRef.current = map;

    return () => {
      activeSnowRef.current = null;
      pendingSnowRef.current = null;
      preloadedSnowRef.current = null;
      failedSources.clear();
      window.removeEventListener("hashchange", syncMapFromHash);
      map.remove();
      mapRef.current = null;
    };
  }, [onInspect, onHover, onTileStatus]);

  useEffect(() => {
    if (!reportLocation) return;
    const map = mapRef.current;
    if (!map) return;
    showInspectionPoint(map, reportLocation.lat, reportLocation.lon);
    map.flyTo({ center: [reportLocation.lon, reportLocation.lat], zoom: Math.max(map.getZoom(), 11) });
  }, [reportLocation]);

  const locateMe = () => {
    setLocationMessage("Finding your location…");
    void requestDevicePosition(navigator.geolocation).then((position) => {
      const { latitude: lat, longitude: lon, accuracy } = position.coords;
      if (!Number.isFinite(lat) || !Number.isFinite(lon) || !Number.isFinite(accuracy)) {
        setLocationMessage("The location fix was invalid. Move the map and adjust the inspection pin manually.");
        return;
      }
      const map = mapRef.current;
      if (!map) return;
      const geometry = accuracyCircle(lon, lat, accuracy);
      const data: GeoJSON.FeatureCollection = { type: "FeatureCollection", features: [
        { type: "Feature", properties: {}, geometry: { type: "Polygon", coordinates: [geometry] } },
        { type: "Feature", properties: {}, geometry: { type: "Point", coordinates: [lon, lat] } }
      ] };
      const source = map.getSource(LOCATION_SOURCE) as maplibregl.GeoJSONSource | undefined;
      if (source) source.setData(data);
      else {
        map.addSource(LOCATION_SOURCE, { type: "geojson", data });
        map.addLayer({ id: LOCATION_ACCURACY, type: "fill", source: LOCATION_SOURCE, filter: ["==", ["geometry-type"], "Polygon"], paint: { "fill-color": "#37bde0", "fill-opacity": 0.18, "fill-outline-color": "#087da1" } });
        map.addLayer({ id: LOCATION_POINT, type: "circle", source: LOCATION_SOURCE, filter: ["==", ["geometry-type"], "Point"], paint: { "circle-radius": 7, "circle-color": "#087da1", "circle-stroke-color": "white", "circle-stroke-width": 2 } });
      }
      suppressNextUrlSyncRef.current = true;
      map.flyTo({ center: [lon, lat], zoom: Math.max(map.getZoom(), 12) });
      setLocationMessage(getLocationAccuracyMessage(accuracy));
    }).catch((error: GeolocationPositionError | Error) => {
      setLocationMessage(getLocationFailureMessage(error));
    });
  };
  locateMeRef.current = locateMe;
  dismissLocationMessageRef.current = () => setLocationMessage("");

  useEffect(() => {
    const map = mapRef.current;
    if (!map) {
      return;
    }

    let cancelled = false;
    const updateLayer = () => {
      if (cancelled || requestedSnowUrlRef.current !== snowTileUrl) return;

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

      if (preloadedSnowRef.current?.url === snowTileUrl) {
        const next = preloadedSnowRef.current;
        preloadedSnowRef.current = null;
        pendingSnowRef.current = next;
        onTileStatus?.("loading");
        if (map.isSourceLoaded(next.sourceId)) {
          const previous = activeSnowRef.current;
          map.setPaintProperty(next.layerId, "raster-opacity", SNOW_OVERLAY_OPACITY);
          activeSnowRef.current = next;
          pendingSnowRef.current = null;
          if (previous) removeSnowLayer(map, previous);
          onTileStatus?.("loaded");
        }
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
        tileSize: SNOW_TILE_SIZE,
        maxzoom: SNOW_MAX_TILE_ZOOM
      });
      map.addLayer({
        id: next.layerId,
        type: "raster",
        source: next.sourceId,
        paint: {
          "raster-opacity": activeSnowRef.current ? 0 : SNOW_OVERLAY_OPACITY,
          "raster-fade-duration": 0,
          "raster-resampling": "linear"
        }
      });
      bringInspectionPointToFront(map);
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

  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    let cancelled = false;
    const preload = () => {
      if (
        cancelled || requestedSnowUrlRef.current !== snowTileUrl ||
        requestedNextSnowUrlRef.current !== nextSnowTileUrl
      ) return;
      const existing = preloadedSnowRef.current;
      if (existing?.url === nextSnowTileUrl) return;
      if (existing) removeSnowLayer(map, existing);
      preloadedSnowRef.current = null;
      if (!nextSnowTileUrl || nextSnowTileUrl === snowTileUrl) return;
      const sequence = ++sourceSequenceRef.current;
      const next = { sourceId: `snow-depth-source-${sequence}`, layerId: `snow-depth-layer-${sequence}`, url: nextSnowTileUrl };
      map.addSource(next.sourceId, {
        type: "raster",
        tiles: [nextSnowTileUrl],
        tileSize: SNOW_TILE_SIZE,
        maxzoom: SNOW_MAX_TILE_ZOOM
      });
      map.addLayer({ id: next.layerId, type: "raster", source: next.sourceId, paint: { "raster-opacity": 0, "raster-fade-duration": 0, "raster-resampling": "linear" } });
      bringInspectionPointToFront(map);
      map.setPaintProperty(next.layerId, "raster-opacity-transition", { duration: 0, delay: 0 });
      preloadedSnowRef.current = next;
    };
    if (map.isStyleLoaded()) preload(); else map.once("load", preload);
    return () => { cancelled = true; };
  }, [snowTileUrl, nextSnowTileUrl]);

  return <div className="relative h-full w-full">
    <div ref={containerRef} data-testid="map-container" className="public-map h-full w-full" />
    {basemapUnavailable ? (
      <div className="basemap-unavailable absolute left-1/2 top-1/2 z-10 w-[min(24rem,calc(100%-2rem))] -translate-x-1/2 -translate-y-1/2 rounded-xl p-4 text-sm shadow-lg" role="alert">
        <strong>Basemap unavailable</strong>
        <p className="mt-1">The snow layer may still load over this plain background. Check your connection or reload to retry the map.</p>
        <button type="button" className="mt-3 rounded border border-white/40 px-3 py-1.5 font-semibold" onClick={() => window.location.reload()}>Reload map</button>
      </div>
    ) : null}
    {locationMessage ? <p className="location-message absolute left-1/2 top-1/2 z-10 w-max max-w-[min(20rem,calc(100%-1.5rem))] -translate-x-1/2 -translate-y-1/2" role="status">{locationMessage}</p> : null}
    {shareMessage ? <p className="share-message absolute left-1/2 top-4 z-20 -translate-x-1/2" role="status" aria-live="polite">{shareMessage}</p> : null}
  </div>;
}

async function copyCurrentUrlToClipboard(): Promise<boolean> {
  const url = window.location.href;
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(url);
      return true;
    }
  } catch {
    // Fall through to the textarea copy path for browsers that reject Clipboard API access.
  }

  const textarea = document.createElement("textarea");
  textarea.value = url;
  textarea.setAttribute("readonly", "");
  textarea.style.position = "fixed";
  textarea.style.opacity = "0";
  document.body.appendChild(textarea);
  textarea.select();
  try {
    return document.execCommand("copy");
  } catch {
    return false;
  } finally {
    textarea.remove();
  }
}

function showInspectionPoint(map: maplibregl.Map, lat: number, lon: number) {
  const data: GeoJSON.FeatureCollection<GeoJSON.Point> = {
    type: "FeatureCollection",
    features: [{ type: "Feature", properties: {}, geometry: { type: "Point", coordinates: [lon, lat] } }]
  };
  const source = map.getSource(INSPECT_POINT_SOURCE) as maplibregl.GeoJSONSource | undefined;
  if (source) {
    source.setData(data);
    return;
  }

  map.addSource(INSPECT_POINT_SOURCE, { type: "geojson", data });
  map.addLayer({
    id: INSPECT_POINT_HALO,
    type: "circle",
    source: INSPECT_POINT_SOURCE,
    paint: { "circle-radius": 10, "circle-color": "#14201f", "circle-stroke-color": "#ffffff", "circle-stroke-width": 2.5 }
  });
  map.addLayer({
    id: INSPECT_POINT_CENTER,
    type: "circle",
    source: INSPECT_POINT_SOURCE,
    paint: { "circle-radius": 3.5, "circle-color": "#9bd8ea", "circle-stroke-color": "#14201f", "circle-stroke-width": 1 }
  });
}

function bringInspectionPointToFront(map: maplibregl.Map) {
  if (map.getLayer(INSPECT_POINT_HALO)) map.moveLayer(INSPECT_POINT_HALO);
  if (map.getLayer(INSPECT_POINT_CENTER)) map.moveLayer(INSPECT_POINT_CENTER);
}

function removeSnowLayer(map: maplibregl.Map, layer: SnowLayerRef) {
  if (map.getLayer(layer.layerId)) {
    map.removeLayer(layer.layerId);
  }
  if (map.getSource(layer.sourceId)) {
    map.removeSource(layer.sourceId);
  }
}

function addStadiaTerrainHillshade(map: maplibregl.Map) {
  const style = map.getStyle();
  if (!style.sources.openmaptiles || map.getLayer(TERRAIN_HILLSHADE_LAYER)) return;

  if (!map.getSource(TERRAIN_SOURCE)) {
    map.addSource(TERRAIN_SOURCE, {
      type: "raster-dem",
      tiles: ["https://tiles.stadiamaps.com/data/terrarium/{z}/{x}/{y}.png"],
      tileSize: 256,
      maxzoom: 12,
      encoding: "terrarium",
      attribution: 'Terrain data: <a href="https://github.com/tilezen/joerd/blob/master/docs/attribution.md" target="_blank">U.S. Geological Survey 3DEP/NED, GMTED2010, and SRTM</a>'
    });
  }

  const firstLineLayer = style.layers.find((layer) => layer.type === "line");
  map.addLayer({
    id: TERRAIN_HILLSHADE_LAYER,
    type: "hillshade",
    source: TERRAIN_SOURCE,
    paint: {
      "hillshade-exaggeration": 0.32,
      "hillshade-shadow-color": "#59665f",
      "hillshade-highlight-color": "#f5f0e5"
    }
  }, firstLineLayer?.id);
}

function emphasizeStadiaCableCars(map: maplibregl.Map) {
  if (!map.getStyle().sources.openmaptiles) return;

  if (map.getLayer("cablecar")) {
    map.setPaintProperty("cablecar", "line-color", "#34434d");
    map.setPaintProperty("cablecar", "line-width", 2.5);
  }
  if (map.getLayer("cablecar-dash")) {
    map.setPaintProperty("cablecar-dash", "line-color", "#fff7e8");
    map.setPaintProperty("cablecar-dash", "line-width", 1.2);
  }
}

function addOpenSnowMapSkiOverlay(map: maplibregl.Map) {
  const style = map.getStyle();
  if (!style.sources.openmaptiles || map.getLayer(OPENSNOWMAP_LAYER)) return;

  if (!map.getSource(OPENSNOWMAP_SOURCE)) {
    map.addSource(OPENSNOWMAP_SOURCE, {
      type: "raster",
      tiles: ["https://tiles.opensnowmap.org/pistes/{z}/{x}/{y}.png"],
      tileSize: 256,
      maxzoom: 18,
      attribution: '<a href="https://www.openstreetmap.org/copyright" target="_blank">© OpenStreetMap contributors (ODbL)</a> · <a href="https://www.opensnowmap.org/" target="_blank">OpenSnowMap (CC BY-SA)</a>'
    });
  }

  const firstSymbolLayer = style.layers.find((layer) => layer.type === "symbol");
  map.addLayer({
    id: OPENSNOWMAP_LAYER,
    type: "raster",
    source: OPENSNOWMAP_SOURCE,
    paint: { "raster-opacity": 0.88 }
  }, firstSymbolLayer?.id);
}
