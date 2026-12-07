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
  frameIntervalHours?: number;
  currentRunTimestamp?: string;
  snapshots?: ForecastSnapshot[];
  horizonHours?: number;
  confidence?: string;
  source?: string;
  sourceUrl?: string;
};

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
    throw new Error(`Snow inspect request failed: ${response.status}`);
  }
  return (await response.json()) as SnowInspectResult;
}
