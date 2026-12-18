import { useEffect, useRef, type KeyboardEvent } from "react";
import type { SnowInspectResult } from "../lib/metadata";

type PopupState = "loading" | "ready" | "unavailable" | "outside" | "error";

type SnowInspectPopupProps = {
  state: PopupState;
  inspect: SnowInspectResult | null;
  depthIn?: number | null;
  isForecast: boolean;
  onClose: () => void;
};

export function SnowInspectPopup({ state, inspect, depthIn, isForecast, onClose }: SnowInspectPopupProps) {
  const closeRef = useRef<HTMLButtonElement>(null);
  useEffect(() => { closeRef.current?.focus(); }, []);

  function handleKeyDown(event: KeyboardEvent<HTMLElement>) {
    if (event.key === "Escape") onClose();
  }

  const value = depthIn === undefined ? inspect?.snowDepthIn : depthIn;
  const label = isForecast ? "Forecast depth" : "Estimated depth";
  const loading = state === "loading";
  const depth = state === "ready" && inspect
    ? value === 0 ? "0 in · no snow" : value === null || value === undefined ? "Unavailable" : `${value.toFixed(1)} in`
    : state === "loading" ? "Loading…"
      : state === "outside" ? "Outside coverage"
        : state === "error" ? "Could not load" : "Unavailable";
  const elevation = state === "ready" && inspect ? formatFeet(inspect.terrain.elevationM) : loading ? "Loading…" : "Unavailable";

  return (
    <section className="snow-inspect-popup" role="region" aria-label="Point inspection" onKeyDown={handleKeyDown}>
      <div className="snow-inspect-heading">
        <h2>{isForecast ? "Forecast" : "Snow at this point"}</h2>
        <button ref={closeRef} className="snow-inspect-close" type="button" aria-label="Close point inspection" onClick={onClose}>×</button>
      </div>

      <dl className="snow-inspect-values" aria-busy={loading}>
        <div className="snow-inspect-depth"><dt>{label}</dt><dd aria-live="polite">{depth}</dd></div>
        <div><dt>Elevation</dt><dd>{elevation}</dd></div>
      </dl>
      {state === "loading" ? <span className="sr-only" role="status">Loading point values</span> : null}
      {state === "outside" ? <span className="sr-only" role="status">This point is outside snow model coverage.</span> : null}
      {state === "unavailable" ? <span className="sr-only" role="status">Snow depth is unavailable at this point.</span> : null}
      {state === "error" ? <span className="sr-only" role="alert">Point values could not be loaded. Try again by selecting the map.</span> : null}

      <details className="snow-inspect-diagnostics">
        <summary>Developer diagnostics</summary>
        {inspect ? <dl>
            <div><dt>Model probability</dt><dd>{formatValue(inspect.snowProbability)}</dd></div>
            <div><dt>Snow class</dt><dd>{inspect.snowBinary === null ? "Unavailable" : inspect.snowBinary ? "Snow" : "No snow"}</dd></div>
            <div><dt>Baseline depth</dt><dd>{formatCmAsInches(inspect.baselineSnowDepthCm)}</dd></div>
            <div><dt>SWE</dt><dd>{formatValue(inspect.sweCm, " cm")}</dd></div>
            <div><dt>Northness</dt><dd>{formatValue(inspect.terrain.northness)}</dd></div>
            <div><dt>Solar exposure</dt><dd>{formatValue(inspect.terrain.solarExposure)}</dd></div>
            <div><dt>Canopy</dt><dd>{formatValue(inspect.terrain.canopyPct, "%")}</dd></div>
          </dl> : null}
      </details>
    </section>
  );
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
