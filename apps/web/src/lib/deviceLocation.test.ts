import { describe, expect, it, vi } from "vitest";
import { accuracyCircle, getLocationAccuracyMessage, getLocationFailureMessage, isInMapCoverage, requestDevicePosition } from "./deviceLocation";

function mockGeolocation() {
  const getCurrentPosition = vi.fn();
  return { getCurrentPosition, api: { getCurrentPosition } as unknown as Geolocation };
}

describe("device location", () => {
  it("requests a one-time high accuracy position with a timeout", async () => {
    const { getCurrentPosition, api } = mockGeolocation();
    const fix = { coords: { latitude: 45.37, longitude: -121.7, accuracy: 25 } } as GeolocationPosition;
    getCurrentPosition.mockImplementation((success: PositionCallback) => success(fix));

    await expect(requestDevicePosition(api)).resolves.toBe(fix);
    expect(getCurrentPosition).toHaveBeenCalledOnce();
    expect(getCurrentPosition.mock.calls[0][2]).toEqual({ enableHighAccuracy: true, timeout: 12000, maximumAge: 0 });
  });

  it.each([[1, "permission denied"], [2, "position unavailable"], [3, "timeout"]])("passes through geolocation failure code %i (%s)", async (code) => {
    const { getCurrentPosition, api } = mockGeolocation();
    const failure = { code, message: "mock failure" } as GeolocationPositionError;
    getCurrentPosition.mockImplementation((_success: PositionCallback, error: PositionErrorCallback) => error(failure));
    await expect(requestDevicePosition(api)).rejects.toBe(failure);
  });

  it("reports unsupported browsers and checks Mt. Hood coverage", async () => {
    await expect(requestDevicePosition(undefined)).rejects.toThrow("unsupported");
    expect(getLocationFailureMessage(new Error("unsupported"))).toContain("does not support location");
    expect(isInMapCoverage(45.37, -121.7)).toBe(true);
    expect(isInMapCoverage(47, -121.7)).toBe(false);
  });

  it("explains poor accuracy, permission denial, timeout, and unavailable fixes", () => {
    expect(getLocationAccuracyMessage(350)).toContain("circle is approximate");
    expect(getLocationAccuracyMessage(30)).toContain("accurate to about 30 m");
    expect(getLocationFailureMessage({ code: 1, message: "denied" } as GeolocationPositionError)).toContain("permission was denied");
    expect(getLocationFailureMessage({ code: 3, message: "timeout" } as GeolocationPositionError)).toContain("timed out");
    expect(getLocationFailureMessage({ code: 2, message: "unavailable" } as GeolocationPositionError)).toContain("Check device location settings");
  });

  it("builds a closed geographic accuracy circle", () => {
    const ring = accuracyCircle(-121.7, 45.37, 50);
    expect(ring).toHaveLength(65);
    expect(ring[0]).toEqual(ring[64]);
    expect(ring[0][1]).not.toBe(45.37);
  });
});
