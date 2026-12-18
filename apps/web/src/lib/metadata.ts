import { API_BASE_URL } from "./config";

export type ModelMetadata = {
  region: string;
  modelVersion: string;
  runTimestamp: string | null;
  dataFreshness: string;
  binaryThreshold?: number;
  tileUrl?: string;
  snowLayers?: SnowLayer[];
  primaryLayer?: string;
  primaryUnits?: string;
  sources: Array<{
    name: string;
    timestamp?: string | null;
    retrievedAt?: string | null;
    url?: string | null;
  }>;
};

export type ForecastSnapshot = {
  step: number;
  validTime: string | null;
  label: string;
  tileUrl: string;
  held?: boolean;
};

export type ForecastMetadata = {
  available: boolean;
  status?: string;
  issueTime?: string;
  inputUpdateTime?: string;
  sourceValidTime?: string | null;
  weatherStartTime?: string | null;
  unmodeledGapSeconds?: number | null;
  gapAssumption?: string | null;
  weatherProvenance?: { start_time: string; end_time: string; source: string; issue_time: string | null; kind: string }[];
  forecastFilledGaps?: { start_time: string; end_time: string; source: string; issue_time: string | null; kind: string }[];
  frameIntervalHours?: number;
  currentRunTimestamp?: string;
  snapshots?: ForecastSnapshot[];
  horizonHours?: number;
  confidence?: string;
  source?: string;
  sourceUrl?: string;
};

/** Select frames for a clock instant without changing their publication IDs. */
export function selectTimelineFrames(
  snapshots: ForecastSnapshot[], now: number, frameIntervalHours = 12
): { frames: ForecastSnapshot[]; selectedIndex: number; expired: ForecastSnapshot | null; allFuture: boolean } {
  const ordered = snapshots.filter((frame) => frame.validTime && Number.isFinite(Date.parse(frame.validTime)))
    .sort((a, b) => Date.parse(a.validTime!) - Date.parse(b.validTime!));
  const eligible = ordered.filter((frame) => Date.parse(frame.validTime!) <= now);
  if (eligible.length) {
    const latest = eligible[eligible.length - 1];
    const maxAgeMs = (Number.isFinite(frameIntervalHours) && frameIntervalHours > 0 ? frameIntervalHours : 12) * 3_600_000;
    if (now - Date.parse(latest.validTime!) >= maxAgeMs) {
      return { frames: [], selectedIndex: 0, expired: latest, allFuture: false };
    }
    const frames = [latest, ...ordered.filter((frame) => Date.parse(frame.validTime!) > now)];
    return { frames, selectedIndex: 0, expired: null, allFuture: false };
  }
  return { frames: [], selectedIndex: 0, expired: ordered[ordered.length - 1] ?? null, allFuture: ordered.length > 0 };
}

export async function fetchLatestForecast(): Promise<ForecastMetadata> {
  const response = await fetch(`${API_BASE_URL}/api/forecast/latest`);
  if (!response.ok) {
    throw new Error(`Forecast request failed with ${response.status}`);
  }
  return response.json() as Promise<ForecastMetadata>;
}

export type SnowLayer = {
  id: string;
  displayName: string;
  units: string;
  valueRange: [number, number];
  colorRamp: string;
  tileUrl: string;
};

export async function fetchLatestMetadata(): Promise<ModelMetadata> {
  const response = await fetch(`${API_BASE_URL}/api/metadata/latest`);

  if (!response.ok) {
    throw new Error(`Metadata request failed with ${response.status}`);
  }

  return response.json() as Promise<ModelMetadata>;
}

export type SnowInspectResult = {
  lat: number;
  lon: number;
  cell: { row: number; col: number } | null;
  modelVersion: string;
  runTimestamp: string;
  binaryThreshold: number;
  snowProbability: number | null;
  snowBinary: number | null;
  snowDepthIn: number | null;
  baselineSnowDepthCm?: number | null;
  sweCm: number | null;
  terrain: Record<string, number | null>;
};

export async function fetchSnowInspect(
  lat: number,
  lon: number
): Promise<SnowInspectResult> {
  const params = new URLSearchParams({
    lat: String(lat),
    lon: String(lon)
  });
  const response = await fetch(`${API_BASE_URL}/api/inspect?${params.toString()}`);
  if (!response.ok) {
    let detail = "";
    try {
      const payload = await response.json() as { detail?: unknown };
      if (typeof payload.detail === "string") detail = payload.detail;
    } catch { /* The response may not contain JSON. */ }
    const error = new Error(detail || `Snow inspect request failed: ${response.status}`) as Error & { status?: number };
    error.status = response.status;
    throw error;
  }
  return (await response.json()) as SnowInspectResult;
}

export type ForecastInspectResult = {
  frameIndex: number;
  validTime: string | null;
  snowDepthCm: number | null;
  snowDepthIn: number | null;
};

export async function fetchForecastInspect(
  frame: number,
  lat: number,
  lon: number
): Promise<ForecastInspectResult> {
  const params = new URLSearchParams({ frame: String(frame), lat: String(lat), lon: String(lon) });
  const response = await fetch(`${API_BASE_URL}/api/forecast/inspect?${params.toString()}`);
  if (!response.ok) {
    let detail = "";
    try {
      const payload = await response.json() as { detail?: unknown };
      if (typeof payload.detail === "string") detail = payload.detail;
    } catch { /* The response may not contain JSON. */ }
    const error = new Error(detail || `Forecast inspect request failed: ${response.status}`) as Error & { status?: number };
    error.status = response.status;
    throw error;
  }
  return (await response.json()) as ForecastInspectResult;
}
