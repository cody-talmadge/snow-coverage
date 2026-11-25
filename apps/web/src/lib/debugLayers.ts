import { API_BASE_URL } from "./config";

export type DebugLayer = {
  id: string;
  displayName: string;
  units: string;
  valueRange: [number, number];
  colorRamp: string;
  tileUrl: string;
};

export type DebugInspectValue = {
  id: string;
  displayName: string;
  units: string;
  value: number | null;
};

export type DebugInspectResult = {
  lat: number;
  lon: number;
  cell: { row: number; col: number } | null;
  values: DebugInspectValue[];
};

export async function fetchDebugLayers(): Promise<DebugLayer[]> {
  const response = await fetch(`${API_BASE_URL}/api/debug/layers`);
  if (!response.ok) {
    throw new Error(`Debug layers request failed: ${response.status}`);
  }
  const body = (await response.json()) as { layers: DebugLayer[] };
  return body.layers.map((layer) => ({
    ...layer,
    tileUrl: layer.tileUrl.startsWith("http") ? layer.tileUrl : `${API_BASE_URL}${layer.tileUrl}`
  }));
}

export async function fetchDebugInspect(lat: number, lon: number): Promise<DebugInspectResult> {
  const params = new URLSearchParams({ lat: String(lat), lon: String(lon) });
  const response = await fetch(`${API_BASE_URL}/api/debug/inspect?${params.toString()}`);
  if (!response.ok) {
    throw new Error(`Debug inspect request failed: ${response.status}`);
  }
  return (await response.json()) as DebugInspectResult;
}

export const TRANSPORT_PREVIEW_URL = `${API_BASE_URL}/api/debug/transport-preview.geojson`;
