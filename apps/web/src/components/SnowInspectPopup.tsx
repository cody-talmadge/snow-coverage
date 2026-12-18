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

    </section>
  );
}

function formatFeet(meters: number | null | undefined) {
  return meters === null || meters === undefined ? "Unavailable" : `${Math.round(meters * 3.28084).toLocaleString("en-US")} ft`;
}
