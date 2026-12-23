import { useCallback, useEffect, useMemo, useRef, useState, type PointerEvent as ReactPointerEvent } from "react";
import { MapView } from "./components/MapView";
import { AdminConsole } from "./components/AdminConsole";
import { About } from "./components/About";
import {
  fetchLatestForecast,
  fetchLatestMetadata,
  fetchSnowInspect,
  fetchForecastInspect,
  type ForecastMetadata,
  type ForecastSnapshot,
  type ModelMetadata,
  type SnowInspectResult,
  type SnowLayer
} from "./lib/metadata";
import { selectTimelineFrames } from "./lib/metadata";
import { API_BASE_URL } from "./lib/config";
import { SNOW_OVERLAY_OPACITY } from "./lib/mapStyle";
import { sampleSnowTile } from "./lib/snowTileColor";
import { SnowInspectPopup } from "./components/SnowInspectPopup";
import { ConditionReportForm, type ReportLocation } from "./components/ConditionReportForm";

const SNOW_DEPTH_BANDS = [
  { label: "<1", color: "#9fe8f3" }, { label: "1–2", color: "#5dc1eb" },
  { label: "2–3", color: "#4491e4" }, { label: "3–6", color: "#5767da" },
  { label: "6–12", color: "#844bcb" }, { label: "12–24", color: "#b539b2" },
  { label: "24–60", color: "#d02d82" }, { label: "60+", color: "#951f4f" }
];
const SNOW_LEGEND_BASE_COLOR = "#d8e8c8";

function formatTime(value: string | null | undefined, options: Intl.DateTimeFormatOptions = {}) {
  if (!value || !Number.isFinite(Date.parse(value))) return "Time unavailable";
  return new Intl.DateTimeFormat(undefined, {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
    timeZone: "America/Los_Angeles",
    timeZoneName: "short",
    ...options
  }).format(new Date(value));
}

function getValidSnapshots(forecast: ForecastMetadata | null): ForecastSnapshot[] {
  if (!forecast?.available || !Array.isArray(forecast.snapshots)) return [];
  const snapshots = forecast.snapshots
    .filter((snapshot) =>
      Number.isInteger(snapshot.step) && snapshot.step >= 0 && Boolean(snapshot.tileUrl) &&
      (snapshot.step === 0 || Boolean(snapshot.validTime && Number.isFinite(Date.parse(snapshot.validTime))))
    )
    .sort((a, b) => a.step - b.step);
  const initial = snapshots.find((snapshot) => snapshot.step === 0);
  const start = Date.parse(initial?.validTime ?? "");
  const weatherStart = Date.parse(forecast.weatherStartTime ?? "");
  const interval = (forecast.frameIntervalHours ?? 0) * 3_600_000;
  if (!initial || !Number.isFinite(start) || !Number.isFinite(weatherStart) || interval <= 0) return snapshots;
  const held: ForecastSnapshot[] = [];
  const firstForecast = snapshots.find((snapshot) => snapshot.step > 0);
  const end = Math.min(weatherStart, firstForecast?.validTime ? Date.parse(firstForecast.validTime) : weatherStart);
  for (let time = start + interval; time <= end && held.length < 100; time += interval) {
    if (time === Date.parse(firstForecast?.validTime ?? "")) break;
    held.push({ ...initial, validTime: new Date(time).toISOString(), label: "Unchanged SNODAS estimate", held: true });
  }
  return [initial, ...held, ...snapshots.filter((snapshot) => snapshot !== initial)];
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

export function App() {
  return window.location.pathname.replace(/\/$/, "") === "/about" ? <About /> : <MapApp />;
}

function MapApp() {
  const [mapUrlSuffix, setMapUrlSuffix] = useState(() => window.location.search + window.location.hash);
  useEffect(() => {
    const update = () => setMapUrlSuffix(window.location.search + window.location.hash);
    window.addEventListener("hashchange", update);
    window.addEventListener("snow-map-location-changed", update);
    return () => { window.removeEventListener("hashchange", update); window.removeEventListener("snow-map-location-changed", update); };
  }, []);
  const [metadata, setMetadata] = useState<ModelMetadata | null>(null);
  const [metadataLoading, setMetadataLoading] = useState(true);
  const [metadataError, setMetadataError] = useState<string | null>(null);
  const [forecast, setForecast] = useState<ForecastMetadata | null>(null);
  const [forecastLoading, setForecastLoading] = useState(true);
  const [forecastError, setForecastError] = useState<string | null>(null);
  const [forecastRefresh, setForecastRefresh] = useState(0);
  const [selectedIndex, setSelectedIndex] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [advanceDue, setAdvanceDue] = useState(false);
  const [tileStatus, setTileStatus] = useState<"loading" | "loaded" | "error">("loading");
  const [inspect, setInspect] = useState<SnowInspectResult | null>(null);
  const [inspectLocation, setInspectLocation] = useState<{ lat: number; lon: number } | null>(null);
  const [inspectState, setInspectState] = useState<"loading" | "ready" | "unavailable" | "outside" | "error">("loading");
  const [forecastDepthIn, setForecastDepthIn] = useState<number | null | undefined>(undefined);
  const [hoverLocation, setHoverLocation] = useState<{ lat: number; lon: number; zoom: number } | null>(null);
  const [activeBand, setActiveBand] = useState<number | null>(null);
  const [now, setNow] = useState(() => Date.now());
  const [reportMode, setReportMode] = useState(false);
  const [reportLocation, setReportLocation] = useState<ReportLocation | null>(null);
  const [selectedMapPoint, setSelectedMapPoint] = useState<ReportLocation | null>(null);
  const selectedValidTimeRef = useRef<string | null>(null);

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
      .then((value) => {
        if (!active) return;
        setForecast(value);
        setForecastError(null);
        const preferredTime = selectedValidTimeRef.current;
        if (preferredTime) {
          const refreshedFrames = selectTimelineFrames(
            getValidSnapshots(value), Date.now(), value.frameIntervalHours ?? 12
          ).frames;
          const preferredIndex = refreshedFrames.findIndex((frame) => frame.validTime === preferredTime);
          setSelectedIndex(preferredIndex >= 0 ? preferredIndex : 0);
        } else {
          setSelectedIndex(0);
        }
      })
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
  const frameIntervalHours = forecast?.frameIntervalHours && forecast.frameIntervalHours > 0 ? forecast.frameIntervalHours : 12;
  const clockSelection = useMemo(
    () => selectTimelineFrames(stale ? [] : snapshots, now, frameIntervalHours),
    [stale, snapshots, now, frameIntervalHours]
  );
  const usableSnapshots = clockSelection.frames;
  const selectedSnapshot = usableSnapshots[selectedIndex] ?? clockSelection.expired;
  selectedValidTimeRef.current = selectedSnapshot?.validTime ?? null;
  const hasForecastFrames = usableSnapshots.some((snapshot) => snapshot.step > 0);
  const showingHeld = Boolean(selectedSnapshot?.held);
  const sourceTime = (!stale && forecast?.sourceValidTime) || metadata?.sources.find((source) => source.name === "NOHRSC Snow Depth")?.timestamp;
  const estimateLabel = sourceTime ? "SNODAS estimate" : "Current estimate";
  const snowTileUrl = clockSelection.allFuture
    ? currentTileUrl
    : selectedSnapshot?.step === 0
    ? withPublicationVersion(absoluteApiUrl(selectedSnapshot.tileUrl), forecast?.currentRunTimestamp) ?? currentTileUrl
    : selectedSnapshot
      ? withPublicationVersion(absoluteApiUrl(selectedSnapshot.tileUrl), forecast?.currentRunTimestamp)
      : currentTileUrl;
  const nextSnapshot = usableSnapshots[selectedIndex + 1];
  const nextSnowTileUrl = nextSnapshot
    ? nextSnapshot.step === 0
      ? withPublicationVersion(absoluteApiUrl(nextSnapshot.tileUrl), forecast?.currentRunTimestamp) ?? currentTileUrl
      : withPublicationVersion(absoluteApiUrl(nextSnapshot.tileUrl), forecast?.currentRunTimestamp)
    : null;
  const onTileStatus = useCallback((status: "loading" | "loaded" | "error") => setTileStatus(status), []);

  useEffect(() => {
    const refreshClock = () => setNow(Date.now());
    const resume = () => { if (document.visibilityState === "visible") refreshClock(); };
    const boundaryTimes = snapshots.map((snapshot) => Date.parse(snapshot.validTime ?? ""))
      .filter((time) => Number.isFinite(time) && time > now);
    if (selectedSnapshot?.validTime) boundaryTimes.push(Date.parse(selectedSnapshot.validTime) + frameIntervalHours * 3_600_000);
    const nextBoundary = Math.min(...boundaryTimes.filter((time) => time > now));
    const delay = Number.isFinite(nextBoundary) ? Math.max(0, nextBoundary - now) : undefined;
    const timer = delay === undefined ? undefined : window.setTimeout(refreshClock, Math.min(delay, 2_147_000_000));
    document.addEventListener("visibilitychange", resume);
    window.addEventListener("focus", refreshClock);
    return () => {
      if (timer !== undefined) window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", resume);
      window.removeEventListener("focus", refreshClock);
    };
  }, [now, snapshots, selectedSnapshot?.validTime, frameIntervalHours]);

  useEffect(() => {
    if (!playing || usableSnapshots.length < 2) return;
    if (selectedIndex >= usableSnapshots.length - 1) { setPlaying(false); return; }
    setAdvanceDue(false);
    const timer = window.setTimeout(() => setAdvanceDue(true), 1000);
    return () => window.clearTimeout(timer);
  }, [playing, selectedIndex, usableSnapshots]);

  useEffect(() => {
    if (!playing || !advanceDue || tileStatus !== "loaded") return;
    setAdvanceDue(false);
    setSelectedIndex((index) => {
      const nextIndex = index + 1;
      selectedValidTimeRef.current = usableSnapshots[nextIndex]?.validTime ?? null;
      return nextIndex;
    });
  }, [playing, advanceDue, tileStatus, usableSnapshots]);

  const handleInspect = useCallback((lat: number, lon: number) => {
    setSelectedMapPoint({ lat, lon });
    setInspectState("loading");
    setInspect(null);
    setForecastDepthIn(undefined);
    setInspectLocation({ lat, lon });
  }, []);
  const handleReportMapPoint = useCallback((lat: number, lon: number) => {
    const point = { lat, lon };
    setSelectedMapPoint(point);
    setReportLocation(point);
    setReportMode(false);
  }, []);
  const beginReport = (point: ReportLocation | null = selectedMapPoint) => {
    setInspectLocation(null);
    setReportLocation(point);
    setReportMode(!point);
  };

  useEffect(() => {
    if (!inspectLocation) return;
    let active = true;
    const snapshot = selectedSnapshot;
    const forecastFrame = snapshot && snapshot.step > 0 && !snapshot.held ? snapshot.step : null;
    setInspectState("loading");
    setInspect(null);
    setForecastDepthIn(undefined);
    const currentRequest = fetchSnowInspect(inspectLocation.lat, inspectLocation.lon);
    const depthRequest = forecastFrame === null
      ? Promise.resolve(null)
      : fetchForecastInspect(forecastFrame, inspectLocation.lat, inspectLocation.lon);
    Promise.all([currentRequest, depthRequest])
      .then(([current, future]) => {
        if (!active) return;
        setInspect(current);
        setForecastDepthIn(future ? future.snowDepthIn : undefined);
        setInspectState("ready");
      })
      .catch((error: unknown) => {
        if (!active) return;
        const status = typeof error === "object" && error !== null && "status" in error ? error.status : undefined;
        const message = error instanceof Error ? error.message.toLowerCase() : "";
        setInspectState(status === 404 && message.includes("outside") ? "outside" : status === 404 ? "unavailable" : "error");
      });
    return () => { active = false; };
  }, [inspectLocation, selectedSnapshot]);
  const handleHover = useCallback((location: { lat: number; lon: number; zoom: number } | null) => {
    if (!location) setActiveBand(null);
    setHoverLocation(location);
  }, []);

  useEffect(() => {
    if (!hoverLocation || !snowTileUrl || tileStatus !== "loaded") {
      setActiveBand(null);
      return;
    }
    let cancelled = false;
    void sampleSnowTile(snowTileUrl, hoverLocation.lat, hoverLocation.lon, hoverLocation.zoom)
      .then((band) => { if (!cancelled) setActiveBand(band); });
    return () => { cancelled = true; };
  }, [hoverLocation, snowTileUrl, tileStatus]);

  const selectIndex = (index: number) => {
    const safeIndex = Math.min(Math.max(index, 0), Math.max(usableSnapshots.length - 1, 0));
    selectedValidTimeRef.current = usableSnapshots[safeIndex]?.validTime ?? null;
    setSelectedIndex(safeIndex);
  };

  const sliderValueText = selectedSnapshot
    ? `${showingHeld ? "Unchanged SNODAS estimate" : selectedSnapshot.step === 0 ? estimateLabel : (selectedSnapshot.label === "Analysis-based estimate" || selectedSnapshot.label === "Estimate with forecast-filled weather" || selectedSnapshot.label === "Estimate with assumed weather" || selectedSnapshot.label === "Forecast with assumed weather") ? selectedSnapshot.label : `Forecast, ${formatHorizon(selectedSnapshot, usableSnapshots)}`}, valid ${formatTime(selectedSnapshot.validTime ?? sourceTime ?? metadata?.runTimestamp)}`
    : "Current snow estimate; no forecast frames available";

  const selectTimelinePosition = (event: ReactPointerEvent<HTMLDivElement>) => {
    const bounds = event.currentTarget.getBoundingClientRect();
    if (bounds.width <= 0) return;
    const progress = Math.min(Math.max((event.clientX - bounds.left) / bounds.width, 0), 1);
    setPlaying(false);
    selectIndex(Math.round(progress * (usableSnapshots.length - 1)));
  };
  const handleTimelinePointerDown = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (event.pointerType === "mouse" && event.button !== 0) return;
    event.currentTarget.setPointerCapture?.(event.pointerId);
    selectTimelinePosition(event);
  };
  const handleTimelinePointerMove = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (event.currentTarget.hasPointerCapture?.(event.pointerId)) selectTimelinePosition(event);
  };
  const handleTimelinePointerUp = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (event.currentTarget.hasPointerCapture?.(event.pointerId)) event.currentTarget.releasePointerCapture?.(event.pointerId);
  };

  return (
    <main className="relative h-full min-h-[34rem] w-full overflow-hidden bg-snow">
      <MapView snowTileUrl={snowTileUrl} nextSnowTileUrl={nextSnowTileUrl} onInspect={handleInspect} onHover={handleHover} onTileStatus={onTileStatus} reportSelection={reportMode || Boolean(reportLocation)} reportLocation={reportLocation} onReportLocation={handleReportMapPoint} />
      <AdminConsole />

      <header className="site-nav fixed inset-x-0 top-0 z-10">
        <a className="site-brand" href={`/${mapUrlSuffix}`} aria-label="Winter Terrain map">
          <img src="/favicon.svg" alt="" width="40" height="40" />
          <span>Winter Terrain</span>
        </a>
        <nav className="site-nav-links" aria-label="Main navigation">
          <a className="site-nav-link is-current" href={`/${mapUrlSuffix}`} aria-current="page">Map</a>
          <a className="site-nav-link" href={`/about${mapUrlSuffix}`}>About</a>
        </nav>
      </header>
      {reportMode ? <div className="report-instruction" role="status"><span>Select the location where you observed conditions.</span><button type="button" onClick={() => setReportMode(false)}>Cancel</button></div> : null}
      {reportLocation && !reportMode ? <div className="condition-overlay"><ConditionReportForm location={reportLocation} onLocationChange={(point) => handleReportMapPoint(point.lat, point.lon)} onClose={() => { setReportLocation(null); }} /></div> : null}

      <div className="snow-bottom-stack absolute bottom-4 left-1/2 z-10 w-[calc(100%-1.5rem)] max-w-[31rem] -translate-x-1/2">
        {(!selectedMapPoint || !inspectLocation) && !reportMode && !reportLocation ? <button className="report-start" type="button" onClick={() => beginReport()}>Report conditions</button> : null}
        <section aria-label="Snow map controls" className="snow-timeline">
        {inspectLocation && !reportLocation ? <SnowInspectPopup
          state={inspectState}
          inspect={inspect}
          depthIn={forecastDepthIn}
          onClose={() => { setInspectLocation(null); setInspect(null); setForecastDepthIn(undefined); }}
          onReport={() => beginReport(inspectLocation)}
        /> : null}
        {usableSnapshots.length > 1 ? (
          <div className="flex items-center gap-3">
            <button type="button" className="snow-play" aria-label={playing ? "Pause timeline" : "Play timeline"} onClick={() => {
              if (selectedIndex >= usableSnapshots.length - 1) {
                selectedValidTimeRef.current = usableSnapshots[0]?.validTime ?? null;
                setSelectedIndex(0);
              }
              setPlaying(!playing);
            }} disabled={!hasForecastFrames}>{playing ? <span aria-hidden="true">Ⅱ</span> : <span aria-hidden="true" className="snow-play-icon">▶</span>}</button>
            <div className="min-w-0 flex-1">
              <div className="flex items-center gap-2 text-xs font-semibold"><span className="text-white/65">Snow</span><span aria-hidden="true" className="text-white/30">·</span><span className="tabular-nums text-sky-200" aria-live="polite">{formatTime(selectedSnapshot?.validTime ?? sourceTime ?? metadata?.runTimestamp, { weekday: "short" })}</span></div>
              <div className="snow-slider-wrap">
                <input id="snow-time-slider" aria-label="Snow coverage time" aria-valuetext={sliderValueText} type="range" min={0} max={usableSnapshots.length - 1} step={1} value={selectedIndex} onChange={(event) => { setPlaying(false); selectIndex(Number(event.target.value)); }} className="snow-time-slider" />
                <div className="snow-ticks" aria-label="Available times" onPointerDown={handleTimelinePointerDown} onPointerMove={handleTimelinePointerMove} onPointerUp={handleTimelinePointerUp} onPointerCancel={handleTimelinePointerUp}>
                  {usableSnapshots.map((snapshot, index) => <button key={`${snapshot.validTime}-${index}`} type="button" tabIndex={-1} className={`snow-tick ${index === selectedIndex ? "is-selected" : ""}`} style={{ left: `${(index / (usableSnapshots.length - 1)) * 100}%` }} title={formatTime(snapshot.validTime, { weekday: "short" })} aria-label={`Show ${formatTime(snapshot.validTime, { weekday: "short" })}`} onClick={() => { setPlaying(false); selectIndex(index); }} />)}
                </div>
              </div>
            </div>
            <details className="snow-info">
              <summary aria-label="About this map" title="About this map">i</summary>
              <div className="snow-info-panel">
                <strong>About this map</strong>
                <p>Snow depth is an experimental estimate, not safety, avalanche, road, or route guidance.</p>
                {forecast?.gapAssumption && forecast.sourceValidTime && forecast.weatherStartTime ? <p>Snow is held unchanged from {formatTime(forecast.sourceValidTime)} until forecast weather begins at {formatTime(forecast.weatherStartTime)}.</p> : null}
                {forecast?.weatherProvenance?.length ? <p>Elapsed weather uses {forecast.weatherProvenance.some((period) => period.kind === "analysis") ? "RTMA temperature and MRMS precipitation analyses" : "saved forecasts"}{forecast.weatherProvenance.some((period) => period.kind === "analysis") && forecast.forecastFilledGaps?.length ? ", with saved forecasts filling gaps" : ""}. Future weather uses the NWS forecast.</p> : null}
                <p>Model processed: {formatTime(metadata?.runTimestamp)}</p>
              </div>
            </details>
          </div>
        ) : (
          <div role="status" className="text-xs text-white/80">
            {metadataLoading || forecastLoading ? "Loading snow data…" : clockSelection.expired && !clockSelection.allFuture ? `Latest estimate from ${formatTime(clockSelection.expired.validTime)}; ${Math.max(0, Math.floor((now - Date.parse(clockSelection.expired.validTime!)) / 3_600_000))} hours old. Data may be out of date.` : clockSelection.allFuture ? "Forecast frames are all in the future; showing the latest available snow estimate." : metadataError ? "Snow data could not be loaded." : !metadata?.runTimestamp ? "No current snow run is available yet." : forecastError || stale || (forecast && !forecast.available) ? "Forecast unavailable. Showing the latest estimate." : "Showing the latest snow estimate."}
          </div>
        )}
        {tileStatus === "error" ? <p role="alert" className="mt-2 text-xs text-amber-200">Map layer unavailable. The previous image may still be displayed.</p> : null}
        <div className="snow-legend" role="img" aria-label="Snow depth (inches) ranges: under 1, 1 to 2, 2 to 3, 3 to 6, 6 to 12, 12 to 24, 24 to 60, and 60 or more. Zero depth is transparent.">
          <div className="snow-legend-heading"><span>Snow depth (inches)</span></div>
          <div className="snow-legend-bands" aria-hidden="true">{SNOW_DEPTH_BANDS.map((band, index) => <div key={band.label} className={`snow-legend-band${index === activeBand ? " is-active" : ""}`}><span style={{ backgroundColor: SNOW_LEGEND_BASE_COLOR }}><i style={{ backgroundColor: band.color, opacity: SNOW_OVERLAY_OPACITY }} /></span><small>{band.label}</small></div>)}</div>
        </div>
        </section>
      </div>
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
