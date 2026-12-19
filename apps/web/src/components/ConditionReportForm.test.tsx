import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ConditionReportForm } from "./ConditionReportForm";
import { pacificDateTimeValue, pacificToIso } from "../lib/conditionReports";

describe("condition report form", () => {
  afterEach(() => { cleanup(); vi.restoreAllMocks(); });

  it("defaults to the actual current Pacific time", () => {
    const expected = pacificDateTimeValue(new Date());
    render(<ConditionReportForm location={{ lat: 45.5, lon: -121.8 }} onLocationChange={() => {}} onAdjust={() => {}} onClose={() => {}} />);
    expect(screen.getByLabelText(/When did you observe/)).toHaveValue(expected);
  });

  it("converts Pacific observation times to UTC", () => {
    expect(pacificToIso("2026-12-19T06:00")).toBe("2026-12-19T14:00:00.000Z");
  });

  it("requires snow coverage and submits optional fields with a selected point", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify({ status: "submitted" }), { status: 200 }));
    render(<ConditionReportForm location={{ lat: 45.5, lon: -121.8 }} onLocationChange={() => {}} onAdjust={() => {}} onClose={() => {}} />);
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
});
