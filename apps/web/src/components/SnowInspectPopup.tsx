import { useEffect, useRef, type KeyboardEvent } from "react";
import type { SnowInspectResult } from "../lib/metadata";

type PopupState = "loading" | "ready" | "unavailable" | "outside" | "error";

type SnowInspectPopupProps = {
  state: PopupState;
  inspect: SnowInspectResult | null;
  depthIn?: number | null;
  onClose: () => void;
  onReport?: () => void;
};

export function SnowInspectPopup({ state, inspect, depthIn, onClose, onReport }: SnowInspectPopupProps) {
  const closeRef = useRef<HTMLButtonElement>(null);
  useEffect(() => { closeRef.current?.focus(); }, []);

  function handleKeyDown(event: KeyboardEvent<HTMLElement>) {
    if (event.key === "Escape") onClose();
  }

  const value = depthIn === undefined ? inspect?.snowDepthIn : depthIn;
  const loading = state === "loading" || (state === "ready" && !inspect);
  const depth = state === "ready" && inspect
    ? formatDepthInches(value)
    : loading ? "Loading…"
      : state === "outside" ? "Outside coverage"
        : state === "error" ? "Could not load" : "Unavailable";
  const elevation = state === "ready" && inspect ? formatFeet(inspect.terrain.elevationM) : loading ? "Loading…" : "Unavailable";

  return (
    <section className="snow-inspect-popup" role="region" aria-label="Point inspection" onKeyDown={handleKeyDown}>
      <div className={`snow-inspect-row${onReport ? " has-report-action" : ""}`}>
        {onReport ? <button type="button" className="report-start report-start-inline" onClick={onReport}>Report conditions</button> : null}
        <dl className="snow-inspect-values snow-inspect-values-centered" aria-busy={loading}>
          <div className="snow-inspect-depth"><dt>Depth</dt><dd aria-live="polite">{depth}</dd></div>
          <div><dt>Elevation</dt><dd>{elevation}</dd></div>
        </dl>
        <button ref={closeRef} className="snow-inspect-close" type="button" aria-label="Close point inspection" onClick={onClose}>×</button>
      </div>
      {loading ? <span className="sr-only" role="status">Loading point values</span> : null}
      {state === "outside" ? <span className="sr-only" role="status">This point is outside snow model coverage.</span> : null}
      {state === "unavailable" ? <span className="sr-only" role="status">Snow depth is unavailable at this point.</span> : null}
      {state === "error" ? <span className="sr-only" role="alert">Point values could not be loaded. Try again by selecting the map.</span> : null}
    </section>
  );
}

function formatDepthInches(value: number | null | undefined) {
  if (value === null || value === undefined) return "Unavailable";
  if (value === 0) return "0 in";
  const rounded = value.toFixed(1);
  return Number(rounded) === 0 ? "<0.1 in" : `${rounded} in`;
}

function formatFeet(meters: number | null | undefined) {
  return meters === null || meters === undefined ? "Unavailable" : `${Math.round(meters * 3.28084).toLocaleString("en-US")} ft`;
}
