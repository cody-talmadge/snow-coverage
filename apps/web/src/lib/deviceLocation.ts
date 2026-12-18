export const MT_HOOD_BOUNDS = { west: -122.45, south: 45.18, east: -121.25, north: 45.82 };

export function isInMapCoverage(lat: number, lon: number): boolean {
  return lon >= MT_HOOD_BOUNDS.west && lon <= MT_HOOD_BOUNDS.east && lat >= MT_HOOD_BOUNDS.south && lat <= MT_HOOD_BOUNDS.north;
}

export function requestDevicePosition(geolocation: Geolocation | undefined): Promise<GeolocationPosition> {
  if (!geolocation) return Promise.reject(new Error("unsupported"));
  return new Promise((resolve, reject) => geolocation.getCurrentPosition(resolve, reject, {
    enableHighAccuracy: true,
    timeout: 12000,
    maximumAge: 0
  }));
}

export function getLocationFailureMessage(error: GeolocationPositionError | Error): string {
  if (error.message === "unsupported") return "Your browser does not support location. You can still move the map and adjust the inspection pin manually.";
  const code = "code" in error ? error.code : 2;
  if (code === 1) return "Location permission was denied. Allow location in your browser settings, or move the map and adjust the inspection pin manually.";
  if (code === 3) return "Location timed out. Try again where you have a clearer signal, or move the map and adjust the inspection pin manually.";
  return "Could not get your location. Check device location settings, or move the map and adjust the inspection pin manually.";
}

export function getLocationAccuracyMessage(accuracy: number): string {
  return accuracy > 100
    ? `Location accuracy is about ${Math.round(accuracy)} m, so the circle is approximate. Adjust the inspection pin manually if needed.`
    : `Location found, accurate to about ${Math.round(accuracy)} m. Adjust the inspection pin manually if needed.`;
}

export function accuracyCircle(lon: number, lat: number, radiusMeters: number): [number, number][] {
  const coordinates: [number, number][] = [];
  const angular = radiusMeters / 6_371_000;
  const latitude = lat * Math.PI / 180;
  const longitude = lon * Math.PI / 180;
  for (let index = 0; index <= 64; index += 1) {
    const bearing = index * 2 * Math.PI / 64;
    const circleLat = Math.asin(Math.sin(latitude) * Math.cos(angular) + Math.cos(latitude) * Math.sin(angular) * Math.cos(bearing));
    const circleLon = longitude + Math.atan2(Math.sin(bearing) * Math.sin(angular) * Math.cos(latitude), Math.cos(angular) - Math.sin(latitude) * Math.sin(circleLat));
    coordinates.push([circleLon * 180 / Math.PI, circleLat * 180 / Math.PI]);
  }
  return coordinates;
}
