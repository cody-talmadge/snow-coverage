import type { StyleSpecification } from "maplibre-gl";
import { MAP_STYLE_URL } from "./config";

export const MT_HOOD_CENTER: [number, number] = [-121.6959, 45.3735];
export const MT_HOOD_INITIAL_ZOOM = 10;
export const PNW_CENTER: [number, number] = [-118.8, 45.6];
export const PNW_INITIAL_ZOOM = 4.6;
export const SNOW_OVERLAY_OPACITY = 0.7;

export const DEV_FALLBACK_STYLE: StyleSpecification = {
  version: 8,
  sources: {
    "osm-dev-raster": {
      type: "raster",
      tiles: ["https://tile.openstreetmap.org/{z}/{x}/{y}.png"],
      tileSize: 256,
      attribution:
        '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
    }
  },
  layers: [
    {
      id: "osm-dev-raster",
      type: "raster",
      source: "osm-dev-raster"
    }
  ]
};

// Used only after a configured provider style fails to load. This keeps
// MapLibre operational so the snow overlay can still be shown, without
// silently sending production traffic to the development OSM tile service.
export const UNAVAILABLE_STYLE: StyleSpecification = {
  version: 8,
  sources: {},
  layers: [
    {
      id: "unavailable-background",
      type: "background",
      paint: { "background-color": "#dce5e5" }
    }
  ]
};

export function getMapStyle(): string | StyleSpecification {
  return MAP_STYLE_URL || DEV_FALLBACK_STYLE;
}

