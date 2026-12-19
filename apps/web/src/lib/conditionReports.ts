export function localDateTimeValue(date = new Date()): string {
  const part = (value: number) => String(value).padStart(2, "0");
  return `${date.getFullYear()}-${part(date.getMonth() + 1)}-${part(date.getDate())}T${part(date.getHours())}:${part(date.getMinutes())}`;
}

export function localDateTimeToIso(value: string) {
  return new Date(value).toISOString();
}

export function isSupportedReportLocation(lat: number, lon: number) {
  return Number.isFinite(lat) && Number.isFinite(lon) && lat >= 45.18 && lat <= 45.82 && lon >= -122.45 && lon <= -121.25;
}
