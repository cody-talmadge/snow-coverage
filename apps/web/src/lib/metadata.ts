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
  liveAdjustments?: {
    solarMeltIn: number;
    canopyMeltIn: number;
    elevationAdjustIn: number;
  };
  liveAdjustmentAmounts?: {
    solarMeltIn: number;
    canopyMeltIn: number;
    elevationMeltIn: number;
  };
  terrain: Record<string, number | null>;
};

export type LiveSnowAdjustments = {
  solarMeltIn: number;
  /** Extra melt in fully open canopy, in inches. */
  canopyMeltIn: number;
  /** Max extra melt below coarse snowline, in inches. */
  elevationAdjustIn: number;
};

export async function fetchSnowInspect(
  lat: number,
  lon: number,
  adjustments: LiveSnowAdjustments
): Promise<SnowInspectResult> {
  const params = new URLSearchParams({
    lat: String(lat),
    lon: String(lon),
    solarMeltIn: String(adjustments.solarMeltIn),
    canopyMeltIn: String(adjustments.canopyMeltIn),
    elevationAdjustIn: String(adjustments.elevationAdjustIn)
  });
  const response = await fetch(`${API_BASE_URL}/api/inspect?${params.toString()}`);
  if (!response.ok) {
    throw new Error(`Snow inspect request failed: ${response.status}`);
  }
  return (await response.json()) as SnowInspectResult;
}
