import { useCallback, useEffect, useMemo, useState } from "react";
import { MapView } from "./components/MapView";
import { AdminConsole } from "./components/AdminConsole";
import {
  fetchLatestForecast,
  fetchLatestMetadata,
  fetchSnowInspect,
  type ForecastMetadata,
  type ForecastSnapshot,
  type ModelMetadata,
  type SnowInspectResult,
  type SnowLayer
} from "./lib/metadata";
import { API_BASE_URL } from "./lib/config";

function formatTime(value: string | null | undefined, options: Intl.DateTimeFormatOptions = {}) {
  if (!value || !Number.isFinite(Date.parse(value))) return "Time unavailable";
  return new Intl.DateTimeFormat(undefined, {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
    ...options
  }).format(new Date(value));
}

function getValidSnapshots(forecast: ForecastMetadata | null): ForecastSnapshot[] {
  if (!forecast?.available || !Array.isArray(forecast.snapshots)) return [];
  return forecast.snapshots
    .filter((snapshot) =>
      Number.isInteger(snapshot.step) && snapshot.step >= 0 && Boolean(snapshot.tileUrl) &&
      (snapshot.step === 0 || Boolean(snapshot.validTime && Number.isFinite(Date.parse(snapshot.validTime))))
    )
    .sort((a, b) => a.step - b.step);
}

function isForecastStale(forecast: ForecastMetadata | null, metadata: ModelMetadata | null) {
  if (!forecast) return false;
  const status = forecast.status?.toLowerCase() ?? "";
  if (status.includes("older") || status.includes("stale") || status.includes("out of date")) return true;
  if (!forecast.available || !forecast.currentRunTimestamp || !metadata?.runTimestamp) return false;
  return Math.abs(Date.parse(forecast.currentRunTimestamp) - Date.parse(metadata.runTimestamp)) > 60_000;
}

function formatHorizon(snapshot: ForecastSnapshot, snapshots: ForecastSnapshot[]) {
  if (snapshot.step === 0) return "Current";
  const current = snapshots.find((item) => item.step === 0);
  if (!current?.validTime || !snapshot.validTime) return snapshot.label || "Forecast";
  const hours = Math.round((Date.parse(snapshot.validTime) - Date.parse(current.validTime)) / 3_600_000);
  return Number.isFinite(hours) && hours > 0 ? `+${hours} hours` : snapshot.label || "Forecast";
}

function returnedHorizonLabel(snapshots: ForecastSnapshot[]) {
  const current = snapshots.find((item) => item.step === 0);
  const last = snapshots[snapshots.length - 1];
  if (!current?.validTime || !last?.validTime || last.step === 0) return "Latest returned frame";
  const hours = Math.max(0, Math.round((Date.parse(last.validTime) - Date.parse(current.validTime)) / 3_600_000));
  if (!hours) return "Latest returned frame";
  if (hours % 24 === 0) return `+${hours / 24} day${hours === 24 ? "" : "s"}`;
  return `+${hours} hours`;
}

export function App() {
  const [metadata, setMetadata] = useState<ModelMetadata | null>(null);
  const [metadataLoading, setMetadataLoading] = useState(true);
  const [metadataError, setMetadataError] = useState<string | null>(null);
  const [forecast, setForecast] = useState<ForecastMetadata | null>(null);
  const [forecastLoading, setForecastLoading] = useState(true);
  const [forecastError, setForecastError] = useState<string | null>(null);
  const [forecastRefresh, setForecastRefresh] = useState(0);
  const [selectedIndex, setSelectedIndex] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [tileStatus, setTileStatus] = useState<"loading" | "loaded" | "error">("loading");
  const [inspect, setInspect] = useState<SnowInspectResult | null>(null);
  const [inspectLoading, setInspectLoading] = useState(false);
  const [inspectError, setInspectError] = useState(false);

  useEffect(() => {
    let active = true;
    fetchLatestMetadata()
      .then((value) => { if (active) { setMetadata(value); setMetadataError(null); } })
      .catch((error: unknown) => { if (active) setMetadataError(error instanceof Error ? error.message : "Model metadata unavailable"); })
      .finally(() => { if (active) setMetadataLoading(false); });
    return () => { active = false; };
  }, []);

  useEffect(() => {
    let active = true;
    setForecastLoading(true);
    setForecastError(null);
    fetchLatestForecast()
      .then((value) => { if (active) { setForecast(value); setForecastError(null); setSelectedIndex(0); } })
      .catch((error: unknown) => { if (active) setForecastError(error instanceof Error ? error.message : "Forecast service unavailable"); })
      .finally(() => { if (active) setForecastLoading(false); });
    return () => { active = false; };
  }, [forecastRefresh]);

  useEffect(() => {
    const refreshPublishedData = () => {
      fetchLatestMetadata()
        .then((value) => { setMetadata(value); setMetadataError(null); })
        .catch(() => setMetadataError("Current snow data could not be refreshed"));
      setForecastRefresh((value) => value + 1);
      setSelectedIndex(0);
      setInspect(null);
    };
    window.addEventListener("snow-publication-updated", refreshPublishedData);
    const timer = window.setInterval(refreshPublishedData, 15 * 60 * 1000);
    return () => {
      window.removeEventListener("snow-publication-updated", refreshPublishedData);
      window.clearInterval(timer);
    };
  }, []);

  const snowLayers = metadata?.snowLayers ?? defaultSnowLayers(metadata?.tileUrl);
  const modeledLayer = snowLayers.find((layer) => layer.id === "modeled_depth") ?? snowLayers[0] ?? null;
  const currentTileUrl = withPublicationVersion(
    absoluteApiUrl(modeledLayer?.tileUrl ?? metadata?.tileUrl), metadata?.runTimestamp
  );
  const snapshots = useMemo(() => getValidSnapshots(forecast), [forecast]);
  const stale = isForecastStale(forecast, metadata);
  const usableSnapshots = stale ? [] : snapshots;
  const selectedSnapshot = usableSnapshots[selectedIndex] ?? null;
  const hasForecastFrames = usableSnapshots.some((snapshot) => snapshot.step > 0);
  const showingForecast = Boolean(selectedSnapshot && selectedSnapshot.step > 0);
  const depthRangeLabel = `0–${modeledLayer?.valueRange?.[1] ?? 635} ${modeledLayer?.units ?? "cm"}`;
  const snowTileUrl = selectedSnapshot?.step === 0
    ? currentTileUrl
    : selectedSnapshot
      ? withPublicationVersion(absoluteApiUrl(selectedSnapshot.tileUrl), forecast?.currentRunTimestamp)
      : currentTileUrl;
  const onTileStatus = useCallback((status: "loading" | "loaded" | "error") => setTileStatus(status), []);

  useEffect(() => {
    if (!playing || usableSnapshots.length < 2) return;
    if (selectedIndex >= usableSnapshots.length - 1) { setPlaying(false); return; }
    const timer = window.setInterval(() => {
      setSelectedIndex((index) => index + 1);
    }, 1800);
    return () => window.clearInterval(timer);
  }, [playing, selectedIndex, usableSnapshots.length]);

  const handleInspect = useCallback((lat: number, lon: number) => {
    setInspectLoading(true);
    setInspectError(false);
    fetchSnowInspect(lat, lon)
      .then((value) => { setInspect(value); setInspectError(false); })
      .catch(() => setInspectError(true))
      .finally(() => setInspectLoading(false));
  }, []);

  const selectIndex = (index: number) => {
    setSelectedIndex(Math.min(Math.max(index, 0), Math.max(usableSnapshots.length - 1, 0)));
    setTileStatus("loading");
  };

  const sliderValueText = selectedSnapshot
    ? `${selectedSnapshot.step === 0 ? "Current snow estimate" : `Forecast, ${formatHorizon(selectedSnapshot, usableSnapshots)}`}, valid ${formatTime(selectedSnapshot.validTime ?? metadata?.runTimestamp)}`
    : "Current snow estimate; no forecast frames available";

  return (
    <main className="relative h-full min-h-[34rem] w-full overflow-hidden bg-snow">
      <MapView snowTileUrl={snowTileUrl} onInspect={handleInspect} onTileStatus={onTileStatus} />
      <AdminConsole />

      <header className="absolute left-3 top-3 z-10 max-w-[calc(100vw-6rem)] rounded-2xl border border-white/80 bg-white/95 px-4 py-3 shadow-lg backdrop-blur sm:left-5 sm:top-5 sm:max-w-sm">
        <p className="text-[10px] font-bold uppercase tracking-[0.18em] text-forest">Mt. Hood · Oregon</p>
        <h1 className="mt-1 text-lg font-semibold leading-tight text-pine sm:text-xl">Snow coverage</h1>
        <p className="mt-1 text-xs text-moraine">
          {metadataLoading ? "Loading latest snow run…" : metadataError ? "Current snow status unavailable" : metadata?.runTimestamp ? `Current run · ${formatTime(metadata.runTimestamp)}` : "No current snow run available"}
        </p>
      </header>

      <div className="absolute right-3 top-3 z-10 hidden rounded-full border border-white/80 bg-white/95 px-3 py-2 text-[11px] font-semibold text-pine shadow-lg backdrop-blur sm:right-5 sm:top-5 sm:block">
        <span className={`mr-2 inline-block h-2 w-2 rounded-full ${showingForecast ? "bg-amber-500" : "bg-sky-600"}`} aria-hidden="true" />
        {showingForecast ? "FORECAST ESTIMATE" : "CURRENT ESTIMATE"}
      </div>

      <section aria-label="Snow map controls" className="absolute inset-x-3 bottom-3 z-10 mx-auto max-h-[58vh] max-w-5xl overflow-y-auto rounded-2xl border border-white/80 bg-white/95 p-4 shadow-2xl backdrop-blur sm:inset-x-5 sm:bottom-5 sm:p-5">
        <div className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
              <span className={`rounded-full px-2.5 py-1 text-[10px] font-bold uppercase tracking-wider ${showingForecast ? "bg-amber-100 text-amber-900" : "bg-sky-100 text-sky-900"}`}>
                {showingForecast ? "Projected snow cover" : "Latest current snow"}
              </span>
              {selectedSnapshot ? <span className="text-xs text-moraine">{selectedSnapshot.label || formatHorizon(selectedSnapshot, usableSnapshots)}</span> : null}
            </div>
            <p className="mt-2 text-base font-semibold text-pine sm:text-lg" aria-live="polite">
              {selectedSnapshot?.validTime
                ? formatTime(selectedSnapshot.validTime, { weekday: "short", year: "numeric" })
                : `Valid time · ${formatTime(metadata?.runTimestamp, { weekday: "short", year: "numeric" })}`}
            </p>
            <p className="mt-0.5 text-xs text-moraine">
              {showingForecast
                ? `Projected valid time · issued ${formatTime(forecast?.issueTime)}`
                : `Model run · ${formatTime(metadata?.runTimestamp)}`}
            </p>
          </div>

          <div className="flex min-w-0 items-center gap-2 sm:justify-end">
            <span className="mr-1 hidden text-xs text-moraine sm:inline">Snow depth</span>
            <div className="h-2 w-24 rounded-full snow-depth-legend sm:w-32" aria-hidden="true" />
            <span className="text-[11px] text-moraine">{depthRangeLabel}</span>
          </div>
        </div>

        <div className="mt-4 border-t border-stone-200 pt-3">
          {usableSnapshots.length > 1 ? (
            <>
              <div className="flex items-center justify-between gap-3">
                <label htmlFor="snow-time-slider" className="text-xs font-semibold text-pine">Time across snow-cover runs</label>
                <span className="text-[11px] tabular-nums text-moraine">{usableSnapshots.length} available {usableSnapshots.length === 1 ? "frame" : "frames"}</span>
              </div>
              <div className="mt-2 flex items-center gap-3">
                <button type="button" className="timeline-button" aria-label="Previous available time" title="Previous available time" disabled={selectedIndex === 0} onClick={() => { setPlaying(false); selectIndex(selectedIndex - 1); }}>‹</button>
                <input
                  id="snow-time-slider"
                  aria-label="Snow coverage time"
                  aria-valuetext={sliderValueText}
                  type="range"
                  min={0}
                  max={usableSnapshots.length - 1}
                  step={1}
                  value={selectedIndex}
                  onChange={(event) => { setPlaying(false); selectIndex(Number(event.target.value)); }}
                  className="snow-time-slider min-w-0 flex-1"
                />
                <button type="button" className="timeline-button" aria-label="Next available time" title="Next available time" disabled={selectedIndex >= usableSnapshots.length - 1} onClick={() => { setPlaying(false); selectIndex(selectedIndex + 1); }}>›</button>
                {hasForecastFrames ? (
                  <button type="button" className="play-button" aria-label={playing ? "Pause timeline" : "Play timeline"} onClick={() => {
                    if (selectedIndex >= usableSnapshots.length - 1) setSelectedIndex(0);
                    setPlaying(!playing);
                  }}>{playing ? "Pause" : "Play"}</button>
                ) : null}
              </div>
              <div className="mt-1 flex justify-between pl-10 pr-10 text-[10px] text-moraine"><span>{usableSnapshots[0]?.step === 0 ? "Current" : usableSnapshots[0]?.label || "First available"}</span><span>{returnedHorizonLabel(usableSnapshots)}</span></div>
            </>
          ) : (
            <div role="status" className="rounded-lg bg-stone-50 px-3 py-2 text-xs text-moraine">
              {metadataLoading || forecastLoading
                ? "Loading current snow and forecast availability…"
                : metadataError
                  ? "Current snow data could not be loaded. Try again later."
                  : !metadata?.runTimestamp
                    ? "No current snow run is available yet. The map will show snow coverage when a run is published."
                    : forecastError
                      ? <span>Forecast times could not be loaded. Showing the latest current snow estimate. <button type="button" className="font-semibold underline" onClick={() => setForecastRefresh((value) => value + 1)}>Retry</button></span>
                      : stale
                        ? `Forecast is out of date${forecast?.status ? `: ${forecast.status}` : ""}. Showing current snow only.`
                        : forecast?.available
                          ? "No valid forecast time frames are available. Showing current snow only."
                          : `Forecast unavailable: ${forecast?.status ?? "No forecast run available"}. Showing current snow only.`}
            </div>
          )}
        </div>

        <div className="mt-3 flex flex-col gap-1 text-[11px] leading-relaxed text-moraine sm:flex-row sm:items-start sm:justify-between sm:gap-5">
          <p aria-live="polite" className="min-h-4">
            {tileStatus === "loading" ? "Loading map layer…" : tileStatus === "error" ? "This snow layer could not load. Try selecting another time or reload." : ""}
            {showingForecast && forecast?.issueTime ? ` Forecast issued ${formatTime(forecast.issueTime)}.` : ""}
          </p>
          <p className="sm:max-w-[28rem] sm:text-right">
            {showingForecast ? "Experimental, unvalidated projected snow-cover estimate; low confidence. Not official weather, avalanche, road, or route guidance." : "Snow depth is an estimate, not safety, avalanche, road, or route guidance."}
          </p>
        </div>

        {inspectLoading || inspectError || inspect ? (
          <div className="mt-3 border-t border-stone-200 pt-3" aria-live="polite">
            <div className="flex items-center justify-between gap-2">
              <h2 className="text-xs font-semibold text-pine">Point inspection · current model</h2>
              {showingForecast ? <span className="text-[10px] text-moraine">Point values are from the current run</span> : null}
            </div>
            {inspectLoading ? <p className="mt-2 text-xs text-moraine">Loading point values…</p> : null}
            {inspectError ? <p className="mt-2 text-xs text-rose-800">Point values could not be loaded. Click the map to try again.</p> : null}
            {inspect ? <><div className="mt-1 text-[11px] text-moraine">{inspect.lat.toFixed(4)}°, {inspect.lon.toFixed(4)}° · {formatFeetFromMeters(inspect.terrain.elevationM)}</div><SnowInspectValues inspect={inspect} /></> : null}
          </div>
        ) : null}

        <details className="mt-3 border-t border-stone-200 pt-2 text-[11px] text-moraine">
          <summary className="cursor-pointer font-medium text-pine focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sky-700">Data details</summary>
          <div className="mt-2 grid gap-1 sm:grid-cols-2">
            <p>Current model run: {formatTime(metadata?.runTimestamp)}</p>
            <p>Forecast issue time: {formatTime(forecast?.issueTime)}</p>
            <p>Weather inputs updated: {formatTime(forecast?.inputUpdateTime)}</p>
            <p>Forecast frames: {usableSnapshots.length} returned and usable</p>
            {forecast?.sourceUrl ? <p>Source: <a className="underline" href={forecast.sourceUrl} target="_blank" rel="noreferrer">{forecast.source ?? "Forecast source"}</a></p> : null}
            {forecast?.confidence ? <p>Confidence: {forecast.confidence}</p> : null}
            {forecast?.status ? <p>Status: {forecast.status}</p> : null}
          </div>
        </details>
      </section>
    </main>
  );
}

function defaultSnowLayers(tileUrl: string | undefined): SnowLayer[] {
  if (!tileUrl) return [];
  return [{ id: "modeled_depth", displayName: "Modeled depth", units: "cm", valueRange: [0, 635], colorRamp: "snow_depth", tileUrl }];
}

function absoluteApiUrl(url: string | undefined) {
  if (!url) return null;
  return url.startsWith("http") ? url : `${API_BASE_URL}${url}`;
}

function withPublicationVersion(url: string | null, version: string | null | undefined) {
  if (!url || !version) return url;
  const separator = url.includes("?") ? "&" : "?";
  return `${url}${separator}publication=${encodeURIComponent(version)}`;
}

function SnowInspectValues({ inspect }: { inspect: SnowInspectResult }) {
  return <div className="mt-2 grid grid-cols-2 gap-x-3 gap-y-1 text-[11px] text-moraine">
    <span>Probability: {formatValue(inspect.snowProbability)}</span>
    <span>Class: {inspect.snowBinary === null ? "nodata" : inspect.snowBinary ? "snow" : "no snow"}</span>
    <span>Modeled: {formatValue(inspect.snowDepthIn, " in")}</span>
    <span>Baseline: {formatInchesFromCm(inspect.baselineSnowDepthCm)}</span>
    <span>SWE: {formatValue(inspect.sweCm, " cm")}</span>
    <span>Northness: {formatValue(inspect.terrain.northness)}</span>
    <span>Solar: {formatValue(inspect.terrain.solarExposure)}</span>
    <span>Canopy: {formatValue(inspect.terrain.canopyPct, "%")}</span>
  </div>;
}

function formatValue(value: number | null | undefined, suffix = "") {
  return value === null || value === undefined ? "no data" : `${value.toFixed(2)}${suffix}`;
}

function formatInchesFromCm(value: number | null | undefined) {
  return value === null || value === undefined ? "no data" : `${(value / 2.54).toFixed(1)} in`;
}

function formatFeetFromMeters(value: number | null | undefined) {
  const elevation = value === null || value === undefined ? null : `${(value * 3.28084).toFixed(0)} ft`;
  return elevation ?? "Elevation unavailable";
}
