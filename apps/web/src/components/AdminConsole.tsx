import { useCallback, useEffect, useState, type FormEvent } from "react";
import { AdminPreviewMap } from "./AdminPreviewMap";
import { adminApi, type AdminJob, type AdminOverview, type ForecastConfig, type ModelConfig } from "../lib/admin";
import { API_BASE_URL } from "../lib/config";

type ConditionReport = { report_id: string; lat: number; lon: number; observed_at: string; snow_coverage: string; depth_in: number | null; surface_type: string | null; notes: string | null; review_status: string; model_context: Record<string, unknown> };

const currentFields = [
  { key: "binary_threshold", label: "Snow classification threshold", unit: "probability", min: 0, max: 1, step: 0.01 },
  { key: "depth_to_swe_multiplier", label: "SWE to depth multiplier", unit: "cm depth / cm SWE", min: 0, max: 20, step: 0.1 },
  { key: "solar_max_reduction", label: "Solar maximum reduction", unit: "factor", min: 0, max: 0.85, step: 0.01 },
  { key: "aspect_southness_max_reduction", label: "South-facing aspect reduction", unit: "factor", min: 0, max: 0.5, step: 0.01 },
  { key: "elevation_retention_per_1000m", label: "Elevation retention", unit: "factor per 1,000 m", min: -0.5, max: 0.5, step: 0.01 },
  { key: "canopy_marginal_max_reduction", label: "Canopy maximum reduction", unit: "factor", min: 0, max: 0.5, step: 0.01 }
] as const;

const forecastFields = [
  { key: "lapse_rate_c_per_km", label: "Temperature lapse rate", unit: "°C / km", min: 0, max: 12, step: 0.1 },
  { key: "snow_to_liquid_ratio", label: "Snow to liquid ratio", unit: "cm snow / cm liquid", min: 1, max: 30, step: 0.5 },
  { key: "temperature_index_melt_mm_swe_per_c_day", label: "Temperature-index melt", unit: "mm SWE / °C / day", min: 0, max: 20, step: 0.1 },
  { key: "solar_melt_increase", label: "Solar exposure melt increase", unit: "maximum fraction", min: 0, max: 1, step: 0.05 },
  { key: "south_facing_melt_increase", label: "South-facing melt increase", unit: "maximum fraction", min: 0, max: 1, step: 0.05 },
  { key: "canopy_melt_reduction", label: "Canopy melt reduction", unit: "maximum fraction", min: 0, max: 1, step: 0.05 },
  { key: "frame_interval_hours", label: "Frame interval", unit: "hours", min: 1, max: 24, step: 1 },
  { key: "forecast_horizon_hours", label: "Forecast horizon", unit: "hours", min: 1, max: 168, step: 1 }
] as const;

export function AdminConsole() {
  const [open, setOpen] = useState(false);
  const [accessAllowed, setAccessAllowed] = useState(false);
  const [authenticated, setAuthenticated] = useState(false);
  const [checking, setChecking] = useState(false);
  const [password, setPassword] = useState("");
  const [config, setConfig] = useState<ModelConfig | null>(null);
  const [forecastConfig, setForecastConfig] = useState<ForecastConfig | null>(null);
  const [overview, setOverview] = useState<AdminOverview | null>(null);
  const [jobs, setJobs] = useState<AdminJob[]>([]);
  const [capabilities, setCapabilities] = useState<{ mode: string; localReady: boolean; cloudRunReady: boolean; cloudRunMissing: string[] } | null>(null);
  const [loading, setLoading] = useState(false);
  const [savingCurrent, setSavingCurrent] = useState(false);
  const [savingForecast, setSavingForecast] = useState(false);
  const [queueing, setQueueing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<string | null>(null);
  const [previewEnabled, setPreviewEnabled] = useState(false);
  const [previewPoint, setPreviewPoint] = useState<Record<string, unknown> | null>(null);
  const [reports, setReports] = useState<ConditionReport[]>([]);
  const [reportStatus, setReportStatus] = useState("");
  const [reportStart, setReportStart] = useState("");
  const [reportEnd, setReportEnd] = useState("");

  useEffect(() => {
    let active = true;
    const checkAccess = () => {
      adminApi.access()
        .then((result) => { if (active) setAccessAllowed(result.authenticated === true); })
        .catch(() => { if (active) { setAccessAllowed(false); setOpen(false); } });
    };
    checkAccess();
    window.addEventListener("focus", checkAccess);
    const timer = window.setInterval(checkAccess, 5 * 60 * 1000);
    return () => { active = false; window.removeEventListener("focus", checkAccess); window.clearInterval(timer); };
  }, []);

  useEffect(() => {
    if (!open) return;
    setChecking(true);
    adminApi.session()
      .then(() => setAuthenticated(true))
      .catch(() => setAuthenticated(false))
      .finally(() => setChecking(false));
  }, [open]);

  const refreshAdminData = useCallback(async () => {
    const [nextOverview, nextConfig, nextForecast, nextJobs, nextCapabilities] = await Promise.all([
      adminApi.overview(), adminApi.config(), adminApi.forecastConfig(), adminApi.jobs(), adminApi.capabilities()
    ]);
    setOverview(nextOverview);
    setConfig(nextConfig);
    setForecastConfig(nextForecast);
    setJobs(nextJobs.jobs);
    setCapabilities(nextCapabilities);
  }, []);

  useEffect(() => {
    if (!open || !authenticated) return;
    setLoading(true);
    setError(null);
    refreshAdminData()
      .catch((cause: unknown) => setError(cause instanceof Error ? cause.message : "Unable to load admin data"))
      .finally(() => setLoading(false));
  }, [open, authenticated, refreshAdminData]);

  const loadReports = useCallback(async () => {
    const params = new URLSearchParams();
    if (reportStart) params.set("start", new Date(`${reportStart}T00:00:00-08:00`).toISOString());
    if (reportEnd) params.set("end", new Date(`${reportEnd}T23:59:59-08:00`).toISOString());
    if (reportStatus) params.set("review_status", reportStatus);
    const response = await fetch(`${API_BASE_URL}/api/admin/condition-reports?${params}`, { credentials: "include" });
    if (!response.ok) throw new Error("Could not load condition reports");
    setReports((await response.json()).reports);
  }, [reportStart, reportEnd, reportStatus]);

  useEffect(() => { if (open && authenticated) loadReports().catch(() => undefined); }, [open, authenticated, loadReports]);

  async function updateReportStatus(reportId: string, status: string) {
    const response = await fetch(`${API_BASE_URL}/api/admin/condition-reports/${reportId}?review_status=${encodeURIComponent(status)}`, { method: "PATCH", credentials: "include" });
    if (!response.ok) throw new Error("Could not update report review status");
    await loadReports();
  }

  const reportQuery = new URLSearchParams();
  if (reportStart) reportQuery.set("start", new Date(`${reportStart}T00:00:00-08:00`).toISOString());
  if (reportEnd) reportQuery.set("end", new Date(`${reportEnd}T23:59:59-08:00`).toISOString());
  if (reportStatus) reportQuery.set("review_status", reportStatus);

  useEffect(() => {
    if (!open || !authenticated || !jobs.some((job) => job.status === "queued" || job.status === "running")) return;
    const timer = window.setInterval(() => {
      adminApi.jobs().then((result) => {
        setJobs(result.jobs);
        if (result.jobs[0]?.status === "success") {
          adminApi.overview().then(setOverview).catch(() => undefined);
        }
      }).catch(() => undefined);
    }, 2000);
    return () => window.clearInterval(timer);
  }, [open, authenticated, jobs]);

  useEffect(() => {
    if (jobs.some((job) => job.status === "success")) {
      window.dispatchEvent(new Event("snow-publication-updated"));
    }
  }, [jobs]);

  async function signIn(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    try {
      await adminApi.login(password);
      setPassword("");
      setAuthenticated(true);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Sign-in failed");
    }
  }

  async function saveCurrent(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!config) return;
    setSavingCurrent(true);
    setError(null);
    setFeedback(null);
    try {
      const saved = await adminApi.saveConfig(currentConfigPayload(config));
      setConfig(saved);
      setFeedback(`Saved current config ${saved.version}.`);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Unable to save current settings");
    } finally {
      setSavingCurrent(false);
    }
  }

  async function saveForecast(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!forecastConfig) return;
    setSavingForecast(true);
    setError(null);
    setFeedback(null);
    try {
      const saved = await adminApi.saveForecastConfig({
        lapse_rate_c_per_km: forecastConfig.lapse_rate_c_per_km,
        snow_to_liquid_ratio: forecastConfig.snow_to_liquid_ratio,
        temperature_index_melt_mm_swe_per_c_day: forecastConfig.temperature_index_melt_mm_swe_per_c_day,
        solar_melt_increase: forecastConfig.solar_melt_increase,
        south_facing_melt_increase: forecastConfig.south_facing_melt_increase,
        canopy_melt_reduction: forecastConfig.canopy_melt_reduction,
        frame_interval_hours: forecastConfig.frame_interval_hours,
        forecast_horizon_hours: forecastConfig.forecast_horizon_hours
      });
      setForecastConfig(saved);
      setFeedback(`Saved forecast config ${saved.version}.`);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Unable to save forecast settings");
    } finally {
      setSavingForecast(false);
    }
  }

  async function generateAndPublish() {
    setQueueing(true);
    setError(null);
    setFeedback(null);
    try {
      const job = await adminApi.recalculate();
      setJobs((existing) => [job, ...existing.filter((item) => item.job_id !== job.job_id)]);
      setFeedback(`Publish job ${job.job_id} queued with saved configs ${job.current_config_version} and ${job.forecast_config_version}.`);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Unable to queue publish job");
    } finally {
      setQueueing(false);
    }
  }

  async function signOut() {
    try { await adminApi.logout(); } catch { /* session may already have expired */ }
    setAuthenticated(false);
    setOverview(null);
    setConfig(null);
    setForecastConfig(null);
    setJobs([]);
  }

  function updateCurrent(key: keyof ModelConfig, value: number) {
    if (config) setConfig({ ...config, [key]: value });
  }

  function updateCurrentRange(key: "depth_probability_ramp_cm" | "swe_probability_ramp_cm", index: number, value: number) {
    if (!config) return;
    const range = [...config[key]];
    range[index] = value;
    setConfig({ ...config, [key]: range });
  }

  function updateForecast(key: keyof ForecastConfig, value: number) {
    if (forecastConfig) setForecastConfig({ ...forecastConfig, [key]: value });
  }

  async function inspectPreview(lat: number, lon: number) {
    if (!config) return;
    try {
      setPreviewPoint(await adminApi.previewInspect(lat, lon, config));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Preview inspection failed");
    }
  }

  async function openPreview() {
    setError(null);
    try {
      const status = await adminApi.previewStatus();
      if (!status.available) {
        setError(status.reason ?? "Draft preview is unavailable.");
        return;
      }
      setPreviewEnabled(true);
      setPreviewPoint(null);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Draft preview is unavailable");
    }
  }

  const hasActiveJob = jobs.some((job) => job.status === "queued" || job.status === "running");
  const frameCount = forecastConfig
    ? Math.floor(forecastConfig.forecast_horizon_hours / forecastConfig.frame_interval_hours) + 1
    : 0;

  return (
    <>
      {accessAllowed ? <button type="button" onClick={() => setOpen(!open)} className="absolute right-3 top-[11rem] z-20 rounded-md border border-white/80 bg-white/95 px-3 py-2 text-sm font-medium text-pine shadow-lg sm:right-4" aria-expanded={open}>
        {open ? "Close admin" : "Admin"}
      </button> : null}
      {open && accessAllowed ? (
        <section aria-label="Admin console" className="absolute right-3 top-[10.5rem] z-20 max-h-[calc(100vh-11rem)] w-[min(38rem,calc(100vw-1.5rem))] overflow-y-auto rounded-lg border border-stone-200 bg-white p-4 shadow-2xl sm:right-4 sm:p-5">
          <div className="flex items-start justify-between gap-3">
            <div><h2 className="text-lg font-semibold text-pine">Admin console</h2><p className="text-xs text-moraine">Run history, private preview, versioned configs, and publish status</p></div>
            {authenticated ? <button className="text-xs text-moraine underline" onClick={signOut}>Sign out</button> : null}
          </div>
          {checking ? <p className="mt-4 text-sm text-moraine">Checking admin session…</p> : null}
          {!checking && !authenticated ? (
            <form className="mt-4 space-y-3" onSubmit={signIn}>
              <label className="block text-sm font-medium text-pine" htmlFor="admin-password">Admin password</label>
              <input id="admin-password" type="password" autoComplete="current-password" value={password} onChange={(event) => setPassword(event.target.value)} required className="w-full rounded border border-stone-300 px-3 py-2 text-sm" />
              <button className="rounded bg-pine px-3 py-2 text-sm font-medium text-white" type="submit">Sign in</button>
            </form>
          ) : null}
          {error ? <p role="alert" className="mt-3 whitespace-pre-wrap rounded bg-red-50 p-2 text-sm text-red-800">{error}</p> : null}
          {feedback ? <p role="status" className="mt-3 rounded bg-green-50 p-2 text-sm text-green-900">{feedback}</p> : null}
          {authenticated ? loading ? <p className="mt-4 text-sm text-moraine">Loading admin data…</p> : (
            <div className="mt-4 space-y-6">
              <section className="space-y-3 border-t border-stone-200 pt-4">
                <div className="flex flex-wrap items-center justify-between gap-2"><h3 className="text-sm font-semibold text-pine">Private condition reports ({reports.length})</h3><a className="rounded border border-pine px-3 py-2 text-xs font-semibold text-pine" href={`${API_BASE_URL}/api/admin/condition-reports.csv?${reportQuery}`} target="_blank" rel="noreferrer">Export CSV</a></div>
                <div className="grid grid-cols-3 gap-2"><label className="text-xs">From<input className="mt-1 w-full rounded border p-1.5" type="date" value={reportStart} onChange={(event) => setReportStart(event.target.value)} /></label><label className="text-xs">Through<input className="mt-1 w-full rounded border p-1.5" type="date" value={reportEnd} onChange={(event) => setReportEnd(event.target.value)} /></label><label className="text-xs">Review status<select className="mt-1 w-full rounded border p-1.5" value={reportStatus} onChange={(event) => setReportStatus(event.target.value)}><option value="">All</option><option value="new">New</option><option value="reviewed">Reviewed</option><option value="excluded">Excluded</option></select></label></div>
                {reports.map((report) => <article key={report.report_id} className="rounded border border-stone-200 p-3 text-xs"><div className="flex justify-between gap-2"><strong>{report.snow_coverage.replace(/_/g, " ")}</strong><span>{new Date(report.observed_at).toLocaleString("en-US", { timeZone: "America/Los_Angeles", timeZoneName: "short" })}</span></div><p className="mt-1">{report.lat.toFixed(5)}, {report.lon.toFixed(5)}{report.depth_in !== null ? ` · ${report.depth_in} in` : ""}{report.surface_type ? ` · ${report.surface_type.replace(/_/g, " ")}` : ""}</p>{report.notes ? <p className="mt-1">{report.notes}</p> : null}<details className="mt-1"><summary>Model comparison</summary><pre className="mt-1 whitespace-pre-wrap">{JSON.stringify(report.model_context, null, 2)}</pre></details><label className="mt-2 block">Review<select className="ml-2 rounded border p-1" value={report.review_status} onChange={(event) => updateReportStatus(report.report_id, event.target.value).catch((cause) => setError(cause.message))}><option value="new">New</option><option value="reviewed">Reviewed</option><option value="excluded">Excluded</option></select></label></article>)}
                {reports.length === 0 ? <p className="text-xs text-moraine">No reports match these filters.</p> : null}
              </section>
              <RunHistory overview={overview} />
              {config ? <form onSubmit={saveCurrent} className="space-y-3 border-t border-stone-200 pt-4">
                <div className="flex items-baseline justify-between"><h3 className="text-sm font-semibold text-pine">Current snow config</h3><span className="text-xs text-moraine">{config.version}</span></div>
                <p className="text-xs text-moraine">Preview uses this draft against the latest stored SNODAS baseline and static rasters. It does not save, run forecasts, or change public data.</p>
                {currentFields.map((field) => <NumberSetting key={field.key} label={field.label} unit={field.unit} min={field.min} max={field.max} step={field.step} value={Number(config[field.key])} onChange={(value) => updateCurrent(field.key, value)} />)}
                <RangeInputs label="Depth probability ramp" value={config.depth_probability_ramp_cm} onChange={(index, value) => updateCurrentRange("depth_probability_ramp_cm", index, value)} />
                <RangeInputs label="SWE probability ramp" value={config.swe_probability_ramp_cm} onChange={(index, value) => updateCurrentRange("swe_probability_ramp_cm", index, value)} />
                <div className="flex flex-wrap gap-2">
                  <button type="button" className="rounded border border-pine px-3 py-2 text-sm font-medium text-pine" onClick={openPreview}>Preview draft current snow</button>
                  <button type="submit" disabled={savingCurrent} className="rounded bg-pine px-4 py-2 text-sm font-medium text-white disabled:opacity-50">{savingCurrent ? "Saving…" : "Save current config version"}</button>
                </div>
                {previewEnabled ? <div className="space-y-2"><AdminPreviewMap tileUrl={adminApi.previewTileUrl(config)} onInspect={inspectPreview} />{previewPoint ? <pre className="max-h-36 overflow-auto rounded bg-stone-50 p-2 text-[11px]">{JSON.stringify(previewPoint, null, 2)}</pre> : <p className="text-xs text-moraine">Click the private preview map to inspect a cell.</p>}</div> : null}
              </form> : null}
              {forecastConfig ? <form onSubmit={saveForecast} className="space-y-3 border-t border-stone-200 pt-4">
                <div className="flex items-baseline justify-between"><h3 className="text-sm font-semibold text-pine">Forecast config</h3><span className="text-xs text-moraine">{forecastConfig.version}</span></div>
                <p className="text-xs text-moraine">Saved separately from current snow settings. One generation creates frame 0 plus up to 14 future frames.</p>
                {forecastFields.map((field) => <NumberSetting key={field.key} label={field.label} unit={field.unit} min={field.min} max={field.max} step={field.step} value={Number(forecastConfig[field.key])} onChange={(value) => updateForecast(field.key, value)} />)}
                <p className="text-xs text-moraine">Terrain melt settings are fractions: 0.2 means up to a 20% increase or reduction. Zero leaves the melt rate unchanged. They apply when the temperature is above freezing.</p>
                <p className="text-xs text-moraine">Current draft sequence: {frameCount} slider stops including frame 0.</p>
                <button type="submit" disabled={savingForecast} className="rounded bg-pine px-4 py-2 text-sm font-medium text-white disabled:opacity-50">{savingForecast ? "Saving…" : "Save forecast config version"}</button>
              </form> : null}
              <section className="space-y-2 border-t border-stone-200 pt-4">
                <h3 className="text-sm font-semibold text-pine">Generate and publish current + forecast</h3>
                <p className="text-xs text-moraine">Uses saved config versions. The pipeline writes immutable run/frame outputs, validates them, then switches the public publication pointer.</p>
                {capabilities?.mode === "cloud_run" && !capabilities.cloudRunReady ? <p className="rounded bg-amber-50 p-2 text-xs text-amber-950">Cloud Run Jobs configuration is incomplete: {capabilities.cloudRunMissing.join("; ")}</p> : null}
                <button type="button" disabled={queueing || hasActiveJob || !(capabilities?.mode === "cloud_run" ? capabilities.cloudRunReady : capabilities?.localReady)} onClick={generateAndPublish} className="rounded bg-pine px-4 py-2 text-sm font-medium text-white disabled:opacity-50">{queueing ? "Queueing…" : "Generate and publish now"}</button>
                {!capabilities?.localReady && capabilities?.mode !== "cloud_run" ? <p className="text-xs text-red-700">Local pipeline executable is not configured or available.</p> : null}
                <JobHistory jobs={jobs} />
              </section>
            </div>
          ) : null}
        </section>
      ) : null}
    </>
  );
}

function RunHistory({ overview }: { overview: AdminOverview | null }) {
  return <section>
    <h3 className="text-sm font-semibold text-pine">Recent current and forecast runs</h3>
    {!overview?.runs.length ? <p className="mt-2 text-sm text-moraine">No model runs found.</p> : <div className="mt-2 space-y-2">
      {overview.runs.map((run) => <article key={run.runId} className="rounded border border-stone-200 p-3 text-xs text-moraine">
        <div className="font-medium text-pine">{formatDate(run.runTimestamp)} · {run.runId}</div>
        <div className="mt-1 font-medium text-pine">{run.runType === "forecast" ? "Forecast sequence" : isSnodasRun(run) ? "Current snow · SNODAS" : "Current snow"}</div>
        <div className="mt-1">Model {run.modelVersion ?? "unknown"} · Current config {run.configVersion ?? "legacy"} · {run.sourceMode ?? "source mode unknown"}</div>
        {run.runType === "forecast" ? <div className="mt-1">NWS issue {formatDate(run.nwsIssueTime)} · updated {formatDate(run.nwsUpdatedAt)} · retrieved {formatDate(run.nwsRetrievedAt)}<br />Sequence {run.sequence?.frameCount ?? "frame count not recorded"} frames · {formatDate(run.sequence?.startValidTime)} to {formatDate(run.sequence?.endValidTime)} · forecast config {run.forecastConfigVersion ?? "not recorded"}</div> : null}
        {run.sources.map((source, index) => <div key={`${source.name}-${index}`} className="mt-1">{source.name ?? "Source"}: product {formatDate(source.sourceTimestamp)} · retrieved {formatDate(source.retrievedAt)}</div>)}
      </article>)}
    </div>}
    <h4 className="mt-4 text-xs font-semibold text-pine">Static data sources · last ingest {formatDate(overview?.staticSources.generatedAt)}</h4>
    {overview?.staticSources.sources.map((source, index) => <p className="mt-1 text-xs text-moraine" key={`${source.name}-${index}`}>{source.name}: retrieved {formatDate(source.retrievedAt)} · product {formatDate(source.sourceTimestamp)}</p>)}
    {!overview?.staticSources.sources.length ? <p className="mt-1 text-xs text-moraine">No static source manifest found.</p> : null}
  </section>;
}

function NumberSetting(props: { label: string; unit: string; min: number; max: number; step: number; value: number; onChange: (value: number) => void }) {
  return <label className="grid grid-cols-[1fr_7rem] items-center gap-x-3 gap-y-0.5 text-sm text-pine">
    <span>{props.label}<span className="block text-[11px] text-moraine">{props.unit} · range {props.min} to {props.max}</span></span>
    <input type="number" min={props.min} max={props.max} step={props.step} value={props.value} onChange={(event) => props.onChange(Number(event.target.value))} className="w-full rounded border border-stone-300 px-2 py-1.5 text-sm" />
  </label>;
}

function RangeInputs({ label, value, onChange }: { label: string; value: number[]; onChange: (index: number, value: number) => void }) {
  return <fieldset className="grid grid-cols-[1fr_5rem_5rem] items-center gap-2 text-sm text-pine">
    <legend className="text-sm">{label}<span className="block text-[11px] text-moraine">cm; range 0–1000, min must be lower</span></legend>
    {value.map((point, index) => <input key={index} aria-label={`${label} ${index === 0 ? "minimum" : "maximum"}`} type="number" min="0" max="1000" step="1" value={point} onChange={(event) => onChange(index, Number(event.target.value))} className="w-full rounded border border-stone-300 px-2 py-1.5 text-sm" />)}
  </fieldset>;
}

function JobHistory({ jobs }: { jobs: AdminJob[] }) {
  if (!jobs.length) return <p className="text-xs text-moraine">No publish jobs yet.</p>;
  return <div className="space-y-2">{jobs.map((job) => <article key={job.job_id} className="rounded border border-stone-200 p-2 text-xs text-moraine">
    <p className="font-medium text-pine">{job.status.toUpperCase()} · {job.job_id}</p>
    <p>Created {formatDate(job.created_at)} · current {job.current_config_version} · forecast {job.forecast_config_version}</p>
    {job.duration_seconds !== undefined ? <p>Pipeline duration {formatDuration(job.duration_seconds)}</p> : null}
    {job.error ? <p className="mt-1 whitespace-pre-wrap text-red-800">Last error: {job.error}</p> : null}
  </article>)}</div>;
}

function formatDuration(totalSeconds: number) {
  const seconds = Math.max(0, Math.round(totalSeconds));
  const minutes = Math.floor(seconds / 60);
  const remainingSeconds = seconds % 60;
  return minutes ? `${minutes}m ${remainingSeconds}s` : `${seconds}s`;
}

function currentConfigPayload(config: ModelConfig) {
  return {
    binary_threshold: config.binary_threshold,
    depth_to_swe_multiplier: config.depth_to_swe_multiplier,
    depth_probability_ramp_cm: config.depth_probability_ramp_cm,
    swe_probability_ramp_cm: config.swe_probability_ramp_cm,
    solar_max_reduction: config.solar_max_reduction,
    aspect_southness_max_reduction: config.aspect_southness_max_reduction,
    elevation_retention_per_1000m: config.elevation_retention_per_1000m,
    canopy_marginal_max_reduction: config.canopy_marginal_max_reduction
  };
}

function isSnodasRun(run: AdminOverview["runs"][number]) {
  return run.sourceMode?.toLowerCase().includes("snodas") || run.sources.some((source) =>
    `${source.name ?? ""} ${source.url ?? ""}`.toLowerCase().includes("snodas")
    || `${source.name ?? ""} ${source.url ?? ""}`.toLowerCase().includes("nohrsc")
  );
}

function formatDate(value: string | null | undefined) {
  return value ? new Date(value).toLocaleString() : "not recorded";
}
