import { MT_HOOD_CENTER, MT_HOOD_INITIAL_ZOOM, PNW_CENTER, PNW_INITIAL_ZOOM } from "./mapStyle";
import { DEFAULT_REGION } from "./region";

export type MapLocation = { center: [number, number]; zoom: number };

export function parseMapLocation(hash: string): MapLocation | null {
  const match = /^#(-?\d+(?:\.\d+)?)\/(-?\d+(?:\.\d+)?)\/(-?\d+(?:\.\d+)?)$/.exec(hash);
  if (!match) return null;

  const zoom = Number(match[1]);
  const lat = Number(match[2]);
  const lon = Number(match[3]);
  if (!Number.isFinite(zoom) || zoom < 0 || zoom > 24 || lat < -90 || lat > 90 || lon < -180 || lon > 180) return null;
  return { center: [lon, lat], zoom };
}

export function getInitialMapLocation(hash: string): MapLocation {
  return parseMapLocation(hash) ?? (DEFAULT_REGION === "pnw"
    ? { center: PNW_CENTER, zoom: PNW_INITIAL_ZOOM }
    : { center: MT_HOOD_CENTER, zoom: MT_HOOD_INITIAL_ZOOM });
}

export function formatMapLocation(zoom: number, lat: number, lon: number): string {
  return `#${zoom.toFixed(2).replace(/\.?0+$/, "")}/${lat.toFixed(4)}/${lon.toFixed(4)}`;
}
