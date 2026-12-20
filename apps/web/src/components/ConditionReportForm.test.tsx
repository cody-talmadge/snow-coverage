import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ConditionReportForm } from "./ConditionReportForm";
import { localDateTimeToIso, localDateTimeValue } from "../lib/conditionReports";

describe("condition report form", () => {
  afterEach(() => { cleanup(); vi.restoreAllMocks(); });

  it("defaults to the actual current device-local time", () => {
    const expected = localDateTimeValue(new Date());
    render(<ConditionReportForm location={{ lat: 45.5, lon: -121.8 }} onLocationChange={() => {}} onClose={() => {}} />);
    expect(screen.getByLabelText(/When did you observe/)).toHaveValue(expected);
  });

  it("converts device-local observation times to UTC", () => {
    expect(localDateTimeToIso("2026-12-19T06:00")).toBe(new Date("2026-12-19T06:00").toISOString());
  });

  it("requires snow coverage and submits optional fields with a selected point", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify({ status: "submitted" }), { status: 200 }));
    render(<ConditionReportForm location={{ lat: 45.5, lon: -121.8 }} onLocationChange={() => {}} onClose={() => {}} />);
    expect(screen.getByRole("button", { name: "Submit report" })).toBeDisabled();
    fireEvent.click(screen.getByLabelText("Patchy snow"));
    fireEvent.change(screen.getByLabelText(/Approximate snow depth/), { target: { value: "8" } });
    fireEvent.change(screen.getByLabelText(/Notes/), { target: { value: "Trail is clearing" } });
    fireEvent.click(screen.getByRole("button", { name: "Submit report" }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
    const request = JSON.parse(String(fetchMock.mock.calls[0][1]?.body));
    expect(request).toMatchObject({ lat: 45.5, lon: -121.8, snow_coverage: "patchy_snow", depth_in: 8, notes: "Trail is clearing" });
    expect(screen.getByText("Thanks for reporting conditions")).toBeInTheDocument();
  });

  it("keeps device accuracy with the device point and clears it after a map change", async () => {
    const original = Object.getOwnPropertyDescriptor(navigator, "geolocation");
    const getCurrentPosition = vi.fn((success: PositionCallback) => success({
      coords: { latitude: 45.51, longitude: -121.81, accuracy: 250 }
    } as GeolocationPosition));
    Object.defineProperty(navigator, "geolocation", { configurable: true, value: { getCurrentPosition } });
    const onLocationChange = vi.fn();
    const renderForm = (location: { lat: number; lon: number }) => <ConditionReportForm location={location} onLocationChange={onLocationChange} onClose={() => {}} />;
    const view = render(renderForm({ lat: 45.5, lon: -121.8 }));
    fireEvent.click(screen.getByRole("button", { name: "Use my location" }));
    await waitFor(() => expect(onLocationChange).toHaveBeenCalledWith({ lat: 45.51, lon: -121.81 }));
    view.rerender(renderForm({ lat: 45.51, lon: -121.81 }));
    expect(screen.getByRole("status")).toHaveTextContent(/250 m.*pin is approximate/);
    view.rerender(renderForm({ lat: 45.52, lon: -121.82 }));
    await waitFor(() => expect(screen.queryByRole("status")).not.toBeInTheDocument());
    if (original) Object.defineProperty(navigator, "geolocation", original);
    else Reflect.deleteProperty(navigator, "geolocation");
  });
});
