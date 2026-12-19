import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { API_BASE_URL } from "../lib/config";
import { getLocationAccuracyMessage, getLocationFailureMessage, requestDevicePosition } from "../lib/deviceLocation";
import { isSupportedReportLocation, pacificDateTimeValue, pacificToIso } from "../lib/conditionReports";

export type ReportLocation = { lat: number; lon: number };
type Props = { location: ReportLocation; onLocationChange: (location: ReportLocation) => void; onClose: () => void };

const coverage = [["bare_ground", "Bare ground"], ["patchy_snow", "Patchy snow"], ["mostly_snow_covered", "Mostly snow covered"], ["fully_snow_covered", "Fully snow covered"]];
const surfaces = [["natural_terrain", "Natural terrain"], ["trail", "Trail"], ["forest_road", "Forest road"], ["plowed_road", "Plowed road"], ["groomed_trail", "Groomed trail"], ["other", "Other"]];

export function ConditionReportForm({ location, onLocationChange, onClose }: Props) {
  const headingRef = useRef<HTMLHeadingElement>(null);
  const [observedAt, setObservedAt] = useState(() => pacificDateTimeValue());
  const [snowCoverage, setSnowCoverage] = useState("");
  const [depth, setDepth] = useState("");
  const [surface, setSurface] = useState("");
  const [notes, setNotes] = useState("");
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);
  const [message, setMessage] = useState("");
  const [geoMessage, setGeoMessage] = useState("");
  const [submissionId, setSubmissionId] = useState("");
  const deviceLocationRef = useRef<ReportLocation | null>(null);
  const geoMessageRef = useRef("");
  const readyLocation = useMemo(() => `Selected location ${location.lat.toFixed(5)}, ${location.lon.toFixed(5)}`, [location]);
  const [observedDate, observedTime = ""] = observedAt.split("T");
  const locationSupported = isSupportedReportLocation(location.lat, location.lon);
  useEffect(() => { headingRef.current?.focus(); }, []);
  function handleKeyDown(event: KeyboardEvent<HTMLElement>) { if (event.key === "Escape") onClose(); }

  function setGeoNotice(message: string) {
    geoMessageRef.current = message;
    setGeoMessage(message);
  }

  function updateObservedDate(value: string) {
    setObservedAt((current) => `${value}T${current.split("T")[1] ?? ""}`);
    setSubmissionId("");
  }

  function updateObservedTime(value: string) {
    setObservedAt((current) => `${current.split("T")[0] ?? ""}T${value}`);
    setSubmissionId("");
  }

  useEffect(() => {
    const deviceLocation = deviceLocationRef.current;
    if (deviceLocation?.lat === location.lat && deviceLocation.lon === location.lon) return;
    deviceLocationRef.current = null;
    if (geoMessageRef.current) setGeoNotice("");
  }, [location.lat, location.lon]);

  async function handleUseMyLocation() {
    setGeoNotice("Finding your location…");
    try {
      const position = await requestDevicePosition(navigator.geolocation);
      const point = { lat: position.coords.latitude, lon: position.coords.longitude };
      if (!Number.isFinite(point.lat) || !Number.isFinite(point.lon) || !Number.isFinite(position.coords.accuracy) || position.coords.accuracy < 0) {
        setGeoNotice("The location fix was invalid. Select the location manually on the map.");
        return;
      }
      deviceLocationRef.current = point;
      onLocationChange(point);
      const accuracyMessage = getLocationAccuracyMessage(position.coords.accuracy).replace("so the circle is approximate.", "so this pin is approximate.");
      setGeoNotice(accuracyMessage || `Location accuracy about ${Math.round(position.coords.accuracy)} m.`);
    } catch (error) { setGeoNotice(getLocationFailureMessage(error as GeolocationPositionError | Error)); }
  }

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault(); setBusy(true); setMessage("");
    const key = submissionId || crypto.randomUUID(); if (!submissionId) setSubmissionId(key);
    try {
      const response = await fetch(`${API_BASE_URL}/api/conditions`, { method: "POST", headers: { "Content-Type": "application/json", "Idempotency-Key": key }, body: JSON.stringify({
        submission_id: key, lat: location.lat, lon: location.lon, observed_at: pacificToIso(observedAt), snow_coverage: snowCoverage,
        depth_in: depth === "" ? null : Number(depth), surface_type: surface || null, notes: notes || null
      }) });
      if (!response.ok) { const body = await response.json().catch(() => ({})); const detail = Array.isArray(body.detail) ? body.detail.map((item: { msg?: string }) => item.msg).filter(Boolean).join(" ") : body.detail; throw new Error(detail || "Report could not be submitted. Please try again."); }
      setDone(true);
    } catch (error) { setMessage(error instanceof Error ? error.message : "Report could not be submitted. Please try again."); }
    finally { setBusy(false); }
  }

  if (done) return <section className="condition-card" role="dialog" aria-modal="true" aria-labelledby="condition-title"><h2 id="condition-title">Thanks for reporting conditions</h2><p>Your private observation was saved for review.</p><button className="condition-primary" onClick={onClose}>Done</button></section>;

  return <section className="condition-card condition-card-form" role="dialog" aria-modal="true" aria-labelledby="condition-title" onKeyDown={handleKeyDown}>
    <div className="condition-heading"><h2 ref={headingRef} id="condition-title" tabIndex={-1}>Report conditions</h2><button type="button" className="condition-close" onClick={onClose} aria-label="Close report form">×</button></div>
    <div className="condition-scroll">
    <form onSubmit={submit}>
      <div className="condition-location"><p aria-live="polite">{readyLocation}</p><p>Select or change the report location by clicking the map.</p>{!locationSupported ? <p className="condition-error" role="alert">This location is outside the Mt. Hood reporting area. Select a point inside the reporting area to continue.</p> : null}<div className="condition-actions"><button type="button" onClick={() => void handleUseMyLocation()}>Use my location</button></div>{geoMessage ? <p role="status">{geoMessage}</p> : null}</div>
      <label className="condition-observed-desktop">When did you observe these conditions? <span>(Pacific time)</span><input required type="datetime-local" value={observedAt} onChange={(event) => { setObservedAt(event.target.value); setSubmissionId(""); }} /></label>
      <div className="condition-observed-mobile">
        <span>When did you observe these conditions? <span>(Pacific time)</span></span>
        <label>Date<input required type="date" value={observedDate} onChange={(event) => updateObservedDate(event.target.value)} /></label>
        <label>Time<input required type="time" value={observedTime} onChange={(event) => updateObservedTime(event.target.value)} /></label>
      </div>
      <fieldset><legend>Snow coverage <span>(required)</span></legend><div className="condition-choices">{coverage.map(([value, label]) => <label key={value}><input required type="radio" name="coverage" value={value} checked={snowCoverage === value} onChange={() => { setSnowCoverage(value); setSubmissionId(""); }} />{label}</label>)}</div></fieldset>
      <label>Approximate snow depth <span>(optional, inches)</span><input type="number" min="0" max="1000" step="0.5" inputMode="decimal" value={depth} onChange={(event) => { setDepth(event.target.value); setSubmissionId(""); }} /></label>
      <label>Surface type <span>(optional)</span><select value={surface} onChange={(event) => { setSurface(event.target.value); setSubmissionId(""); }}><option value="">Choose a surface</option>{surfaces.map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
      <label>Notes <span>(optional, up to 500 characters)</span><textarea maxLength={500} rows={2} value={notes} onChange={(event) => { setNotes(event.target.value); setSubmissionId(""); }} /></label>
      <p className="condition-privacy">We store your reported location and condition details so the site owner can evaluate the snow model. Reports are private to the site owner. We don’t ask for your name or email. Device location is requested only if you choose “Use my location.”</p>
      {message ? <p className="condition-error" role="alert">{message}</p> : null}
      <button className="condition-primary" type="submit" disabled={busy || !snowCoverage || !locationSupported}>{busy ? "Submitting…" : "Submit report"}</button>
    </form>
    </div>
  </section>;
}
