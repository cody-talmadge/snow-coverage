import { API_BASE_URL } from "./config";

export type ModelConfig = {
  version: string;
  model_version: string;
  binary_threshold: number;
  depth_to_swe_multiplier: number;
  depth_probability_ramp_cm: number[];
  swe_probability_ramp_cm: number[];
  solar_max_reduction: number;
  aspect_southness_max_reduction: number;
  elevation_retention_per_1000m: number;
  canopy_marginal_max_reduction: number;
  saved_at?: string;
};

export type ForecastConfig = {
  version: string;
  model_version: string;
  lapse_rate_c_per_km: number;
  snow_to_liquid_ratio: number;
  temperature_index_melt_mm_swe_per_c_day: number;
  solar_melt_increase: number;
  south_facing_melt_increase: number;
  canopy_melt_reduction: number;
  frame_interval_hours: number;
  forecast_horizon_hours: number;
  saved_at?: string;
};

export type AdminJob = {
  job_id: string;
  job_type: string;
  status: "queued" | "running" | "success" | "failure";
  created_at: string;
  started_at?: string;
  finished_at?: string;
  duration_seconds?: number;
  current_config_version: string;
  forecast_config_version: string;
  error: string | null;
  publication?: Record<string, unknown>;
};

export type AdminOverview = {
  checkedAt: string;
  latestRun: AdminRun | null;
  runs: AdminRun[];
  staticSources: { generatedAt: string | null; sources: AdminSource[] };
};

export type AdminRun = {
  runId: string;
  runTimestamp: string | null;
  requestedDate: string | null;
  runType: "current_snow" | "forecast";
  modelVersion: string | null;
  configVersion: string | null;
  forecastConfigVersion: string | null;
  sourceMode: string | null;
  nwsIssueTime: string | null;
  nwsUpdatedAt: string | null;
  nwsRetrievedAt: string | null;
  sequence: { frameCount: number | null; startValidTime: string | null; endValidTime: string | null } | null;
  sources: AdminSource[];
};

export type AdminSource = {
  name: string | null;
  sourceTimestamp: string | null;
  retrievedAt: string | null;
  url?: string | null;
};

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE_URL}/api/admin${path}`, {
    ...init,
    credentials: "include",
    headers: { "Content-Type": "application/json", ...init?.headers }
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => null) as { detail?: string } | null;
    throw new Error(payload?.detail ?? `Admin request failed (${response.status})`);
  }
  return response.json() as Promise<T>;
}

export const adminApi = {
  access: () => request<{ authenticated: boolean }>("/access", { cache: "no-store", redirect: "error" }),
  session: () => request<{ authenticated: boolean }>("/session"),
  login: (password: string) => request<{ authenticated: boolean }>("/login", {
    method: "POST", body: JSON.stringify({ password })
  }),
  logout: () => request<{ authenticated: boolean }>("/logout", { method: "POST" }),
  overview: () => request<AdminOverview>("/overview"),
  config: () => request<ModelConfig>("/config"),
  forecastConfig: () => request<ForecastConfig>("/forecast-config"),
  jobs: () => request<{ jobs: AdminJob[] }>("/jobs"),
  capabilities: () => request<{ mode: string; localReady: boolean; cloudRunReady: boolean; cloudRunMissing: string[] }>("/jobs/capabilities"),
  recalculate: () => request<AdminJob>("/recalculate", { method: "POST" }),
  previewInspect: (lat: number, lon: number, config: ModelConfig) => request<Record<string, unknown>>("/preview/inspect", {
    method: "POST", body: JSON.stringify({ lat, lon, config: {
      binary_threshold: config.binary_threshold,
      depth_to_swe_multiplier: config.depth_to_swe_multiplier,
      depth_probability_ramp_cm: config.depth_probability_ramp_cm,
      swe_probability_ramp_cm: config.swe_probability_ramp_cm,
      solar_max_reduction: config.solar_max_reduction,
      aspect_southness_max_reduction: config.aspect_southness_max_reduction,
      elevation_retention_per_1000m: config.elevation_retention_per_1000m,
      canopy_marginal_max_reduction: config.canopy_marginal_max_reduction
    } })
  }),
  previewStatus: () => request<{ available: boolean; reason?: string; baseRunId?: string }>("/preview/status"),
  previewTileUrl: (config: ModelConfig) => {
    const draft = JSON.stringify({
      binary_threshold: config.binary_threshold,
      depth_to_swe_multiplier: config.depth_to_swe_multiplier,
      depth_probability_ramp_cm: config.depth_probability_ramp_cm,
      swe_probability_ramp_cm: config.swe_probability_ramp_cm,
      solar_max_reduction: config.solar_max_reduction,
      aspect_southness_max_reduction: config.aspect_southness_max_reduction,
      elevation_retention_per_1000m: config.elevation_retention_per_1000m,
      canopy_marginal_max_reduction: config.canopy_marginal_max_reduction
    });
    return `${API_BASE_URL}/api/admin/preview/tiles/{z}/{x}/{y}.png?draft=${encodeURIComponent(draft)}`;
  },
  saveConfig: (config: Omit<ModelConfig, "version" | "model_version" | "saved_at">) =>
    request<ModelConfig>("/config", { method: "PUT", body: JSON.stringify(config) }),
  saveForecastConfig: (config: Omit<ForecastConfig, "version" | "model_version" | "saved_at">) =>
    request<ForecastConfig>("/forecast-config", { method: "PUT", body: JSON.stringify(config) })
};
