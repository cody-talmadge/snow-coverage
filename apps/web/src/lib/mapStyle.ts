import type { StyleSpecification } from "maplibre-gl";
import { MAP_STYLE_URL } from "./config";

export const MT_HOOD_CENTER: [number, number] = [-121.6959, 45.3735];
export const MT_HOOD_INITIAL_ZOOM = 10;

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

export function getMapStyle(): string | StyleSpecification {
  return MAP_STYLE_URL || DEV_FALLBACK_STYLE;
}

