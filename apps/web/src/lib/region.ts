export const DEFAULT_REGION = import.meta.env.VITE_REGION === "pnw" ? "pnw" : "mt_hood";

export const REGION_BOUNDS = DEFAULT_REGION === "pnw"
  ? { west: -124.8, south: 41.9, east: -111, north: 49.1 }
  : { west: -122.45, south: 45.18, east: -121.25, north: 45.82 };
