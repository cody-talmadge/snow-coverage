// The tile is already colorized by the API. Sampling it avoids another point
// inspection request, although its 8-bit colors only approximate depth.
const COLORS = [
  [159, 232, 243], [93, 193, 235], [68, 145, 228], [87, 103, 218],
  [132, 75, 203], [181, 57, 178], [208, 45, 130], [149, 31, 79]
];
export const SNOW_TILE_SIZE = 512;
export const SNOW_MAX_TILE_ZOOM = 11;
const MAX_CACHED_TILES = 16;
const tiles = new Map<string, Promise<ImageData | null>>();

export function bandForPixel(pixel: ArrayLike<number>): number | null {
  // Transparent pixels have no model coverage or no snow. Reject blended
  // no-data edges and colors that do not match this version of the palette.
  if (pixel[3] < 180) return null;
  // Canvas decoding can round semi-transparent PNG channels by one or two
  // values. Match the capped color directly before projecting onto the ramp.
  const deepest = COLORS[COLORS.length - 1];
  if (deepest.reduce((sum, value, channel) => sum + (pixel[channel] - value) ** 2, 0) <= 2 ** 2) return 7;
  let bestDistance = Infinity;
  let bestBand: number | null = null;
  for (let i = 0; i < COLORS.length - 1; i++) {
    const a = COLORS[i];
    const b = COLORS[i + 1];
    const direction = b.map((value, channel) => value - a[channel]);
    const t = Math.max(0, Math.min(1, direction.reduce((sum, value, channel) => sum + (pixel[channel] - a[channel]) * value, 0) / direction.reduce((sum, value) => sum + value * value, 0)));
    const distance = direction.reduce((sum, value, channel) => sum + (pixel[channel] - a[channel] - t * value) ** 2, 0);
    if (distance < bestDistance) {
      bestDistance = distance;
      bestBand = t >= 0.99 ? i + 1 : i;
    }
  }
  return bestDistance <= 20 ** 2 ? bestBand : null;
}

function loadTile(url: string): Promise<ImageData | null> {
  const existing = tiles.get(url);
  if (existing) return existing;
  const promise = new Promise<ImageData | null>((resolve) => {
    const image = new Image();
    image.crossOrigin = "anonymous";
    image.onload = () => {
      try {
        const canvas = document.createElement("canvas");
        canvas.width = image.naturalWidth;
        canvas.height = image.naturalHeight;
        const context = canvas.getContext("2d", { willReadFrequently: true });
        if (!context) return resolve(null);
        context.drawImage(image, 0, 0);
        resolve(context.getImageData(0, 0, canvas.width, canvas.height));
      } catch {
        resolve(null);
      }
    };
    image.onerror = () => resolve(null);
    image.src = url;
  });
  tiles.set(url, promise);
  if (tiles.size > MAX_CACHED_TILES) tiles.delete(tiles.keys().next().value!);
  void promise.then((data) => { if (!data && tiles.get(url) === promise) tiles.delete(url); });
  return promise;
}

export async function sampleSnowTile(
  template: string, lat: number, lon: number, mapZoom: number
): Promise<number | null> {
  // These tiles are 512px, so their source zoom matches the map zoom.
  const zoom = Math.max(0, Math.min(SNOW_MAX_TILE_ZOOM, Math.floor(mapZoom)));
  const n = 2 ** zoom;
  const latitude = Math.max(-85.051129, Math.min(85.051129, lat)) * Math.PI / 180;
  const worldX = ((lon + 180) / 360 * n % n + n) % n;
  const worldY = Math.max(0, Math.min(n - Number.EPSILON * n, (1 - Math.asinh(Math.tan(latitude)) / Math.PI) / 2 * n));
  const x = Math.floor(worldX);
  const y = Math.floor(worldY);
  const url = template.replace("{z}", String(zoom)).replace("{x}", String(x)).replace("{y}", String(y));
  const tile = await loadTile(url);
  if (!tile) return null;
  const px = Math.min(tile.width - 1, Math.floor((worldX - x) * tile.width));
  const py = Math.min(tile.height - 1, Math.floor((worldY - y) * tile.height));
  const offset = (py * tile.width + px) * 4;
  return bandForPixel(tile.data.subarray(offset, offset + 4));
}
