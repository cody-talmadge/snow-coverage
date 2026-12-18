import { useEffect, useRef, type KeyboardEvent } from "react";
import type { SnowInspectResult } from "../lib/metadata";

type PopupState = "loading" | "ready" | "unavailable" | "outside" | "error";

type SnowInspectPopupProps = {
  coordinates: { lat: number; lon: number };
  state: PopupState;
  inspect: SnowInspectResult | null;
  depthIn?: number | null;
  isForecast: boolean;
  validTime: string | null;
  onClose: () => void;
};

export function SnowInspectPopup({ coordinates, state, inspect, depthIn, isForecast, validTime, onClose }: SnowInspectPopupProps) {
  const closeRef = useRef<HTMLButtonElement>(null);
  useEffect(() => { closeRef.current?.focus(); }, []);

  function handleKeyDown(event: KeyboardEvent<HTMLElement>) {
    if (event.key === "Escape") onClose();
  }

  const value = depthIn === undefined ? inspect?.snowDepthIn : depthIn;
  const label = isForecast ? "Forecast depth" : "Estimated depth";
  const time = validTime ? formatPacificTime(validTime) : "Time unavailable";

  return (
    <section className="snow-inspect-popup" role="region" aria-label="Point inspection" onKeyDown={handleKeyDown}>
      <div className="snow-inspect-heading">
        <div>
          <h2>{isForecast ? "Forecast" : "Snow at this point"}</h2>
          <p className="snow-inspect-coordinates">{coordinates.lat.toFixed(4)}°, {coordinates.lon.toFixed(4)}°</p>
        </div>
        <button ref={closeRef} className="snow-inspect-close" type="button" aria-label="Close point inspection" onClick={onClose}>×</button>
      </div>

      {state === "loading" ? <p className="snow-inspect-message" role="status">Loading point values…</p> : null}
      {state === "outside" ? <p className="snow-inspect-message" role="status">This point is outside snow model coverage.</p> : null}
      {state === "unavailable" ? <p className="snow-inspect-message" role="status">Snow depth is unavailable at this point.</p> : null}
      {state === "error" ? <p className="snow-inspect-message" role="alert">Point values could not be loaded. Try again by selecting the map.</p> : null}

      {state === "ready" && inspect ? <>
        <dl className="snow-inspect-values">
          <div className="snow-inspect-depth"><dt>{label}</dt><dd>{value === 0 ? "0 in · no snow" : value === null || value === undefined ? "Unavailable" : `${value.toFixed(1)} in`}</dd></div>
          <div><dt>Elevation</dt><dd>{formatFeet(inspect.terrain.elevationM)}</dd></div>
          <div><dt>{isForecast ? "Forecast valid" : "Valid time"}</dt><dd>{time}</dd></div>
        </dl>
        <details className="snow-inspect-diagnostics">
          <summary>Developer diagnostics</summary>
          <dl>
            <div><dt>Model probability</dt><dd>{formatValue(inspect.snowProbability)}</dd></div>
            <div><dt>Snow class</dt><dd>{inspect.snowBinary === null ? "Unavailable" : inspect.snowBinary ? "Snow" : "No snow"}</dd></div>
            <div><dt>Baseline depth</dt><dd>{formatCmAsInches(inspect.baselineSnowDepthCm)}</dd></div>
            <div><dt>SWE</dt><dd>{formatValue(inspect.sweCm, " cm")}</dd></div>
            <div><dt>Northness</dt><dd>{formatValue(inspect.terrain.northness)}</dd></div>
            <div><dt>Solar exposure</dt><dd>{formatValue(inspect.terrain.solarExposure)}</dd></div>
            <div><dt>Canopy</dt><dd>{formatValue(inspect.terrain.canopyPct, "%")}</dd></div>
          </dl>
        </details>
      </> : null}
    </section>
  );
}

function formatPacificTime(value: string) {
  if (!Number.isFinite(Date.parse(value))) return "Time unavailable";
  return new Intl.DateTimeFormat("en-US", {
    month: "short", day: "numeric", year: "numeric", hour: "numeric", minute: "2-digit",
    timeZone: "America/Los_Angeles", timeZoneName: "short"
  }).format(new Date(value));
}

function formatFeet(meters: number | null | undefined) {
  return meters === null || meters === undefined ? "Unavailable" : `${Math.round(meters * 3.28084).toLocaleString("en-US")} ft`;
}

function formatValue(value: number | null | undefined, suffix = "") {
  return value === null || value === undefined ? "Unavailable" : `${value.toFixed(2)}${suffix}`;
}

function formatCmAsInches(value: number | null | undefined) {
  return value === null || value === undefined ? "Unavailable" : `${(value / 2.54).toFixed(1)} in`;
}
