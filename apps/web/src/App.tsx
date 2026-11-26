import { useCallback, useEffect, useState } from "react";
import { MapView } from "./components/MapView";
import {
  fetchLatestMetadata,
  fetchSnowInspect,
  type LiveSnowAdjustments,
  type ModelMetadata,
  type SnowLayer,
  type SnowInspectResult
} from "./lib/metadata";
import { API_BASE_URL } from "./lib/config";

const DEFAULT_LIVE_SNOW_ADJUSTMENTS: LiveSnowAdjustments = {
  solarMeltIn: 90,
  canopyMeltIn: 90,
  elevationAdjustIn: 200
};

function formatRunStatus(metadata: ModelMetadata | null, isLoading: boolean, error: string | null) {
  if (isLoading) {
    return "Loading model status";
  }

  if (error) {
    return "Model status unavailable";
  }

  if (!metadata?.runTimestamp) {
    return "No model run yet";
  }

  return `Latest model run: ${new Date(metadata.runTimestamp).toLocaleString()}`;
}

export function App() {
  const [metadata, setMetadata] = useState<ModelMetadata | null>(null);
  const [isLoadingMetadata, setIsLoadingMetadata] = useState(true);
  const [metadataError, setMetadataError] = useState<string | null>(null);
  const [inspect, setInspect] = useState<SnowInspectResult | null>(null);

  useEffect(() => {
    let isMounted = true;

    fetchLatestMetadata()
      .then((latestMetadata) => {
        if (isMounted) {
          setMetadata(latestMetadata);
          setMetadataError(null);
        }
      })
      .catch((error: unknown) => {
        if (isMounted) {
          setMetadataError(error instanceof Error ? error.message : "Unknown metadata error");
        }
      })
      .finally(() => {
        if (isMounted) {
          setIsLoadingMetadata(false);
        }
      });

    return () => {
      isMounted = false;
    };
  }, []);

  const snowLayers = metadata?.snowLayers ?? defaultSnowLayers(metadata?.tileUrl);
  const modeledSnowLayer = snowLayers.find((layer) => layer.id === "modeled_depth") ?? snowLayers[0] ?? null;
  const snowTileUrl = withLiveSnowParams(
    absoluteApiUrl(modeledSnowLayer?.tileUrl ?? metadata?.tileUrl),
    DEFAULT_LIVE_SNOW_ADJUSTMENTS,
    modeledSnowLayer?.id
  );

  const handleInspect = useCallback((lat: number, lon: number) => {
    fetchSnowInspect(lat, lon, DEFAULT_LIVE_SNOW_ADJUSTMENTS)
      .then(setInspect)
      .catch(() => setInspect(null));
  }, []);

  return (
    <main className="relative h-full w-full overflow-hidden bg-snow">
      <MapView snowTileUrl={snowTileUrl} onInspect={handleInspect} />

      <section
        aria-label="Application status"
        data-testid="status-panel"
        className="absolute left-3 top-3 z-10 max-w-[calc(100vw-1.5rem)] rounded-md border border-white/80 bg-white/95 px-4 py-3 shadow-lg backdrop-blur sm:left-4 sm:top-4 sm:max-w-sm"
      >
        <h1 className="text-base font-semibold leading-tight text-pine sm:text-lg">
          Mt. Hood Snow Coverage
        </h1>
        <p className="mt-1 text-sm text-moraine">
          {formatRunStatus(metadata, isLoadingMetadata, metadataError)}
        </p>
        <p className="mt-2 text-xs text-moraine">
          Region: {metadata?.region ?? "Mt. Hood pilot area"} · Data:{" "}
          {metadata?.dataFreshness ?? "pending"}
        </p>
      </section>

      <aside
        aria-label="Map legend"
        data-testid="legend"
        className="absolute bottom-7 left-3 z-10 w-[min(22rem,calc(100vw-1.5rem))] rounded-md border border-white/80 bg-white/95 px-4 py-3 shadow-lg backdrop-blur sm:bottom-8 sm:left-4"
      >
        <div className="flex items-center justify-between gap-4">
          <span className="text-sm font-medium text-pine">
            {modeledSnowLayer?.displayName ?? "Modeled depth"}
          </span>
          <span className="text-xs text-moraine">in</span>
        </div>
        <div className={`mt-3 h-2 rounded-full ${legendClass(modeledSnowLayer?.colorRamp ?? "snow_depth")}`} />
        <div className="mt-2 flex justify-between text-[11px] text-moraine">
          <span>0</span>
          <span>250+ in</span>
        </div>
        <p className="mt-3 border-t border-stone-200 pt-2 text-xs leading-relaxed text-moraine">
          Snow values are estimates. They are not safety, avalanche, road, or route guidance.
        </p>
        {inspect ? (
          <div data-testid="inspect-panel" className="mt-3 border-t border-stone-200 pt-3">
            <div className="text-xs font-medium text-pine">
              Cell {inspect.cell?.row ?? "-"}, {inspect.cell?.col ?? "-"}
            </div>
            <SnowInspectValues inspect={inspect} />
          </div>
        ) : null}
      </aside>
    </main>
  );
}

function defaultSnowLayers(tileUrl: string | undefined): SnowLayer[] {
  if (!tileUrl) {
    return [];
  }
  return [
    {
      id: "modeled_depth",
      displayName: "Modeled depth",
      units: "in",
      valueRange: [0, 250],
      colorRamp: "snow_depth",
      tileUrl
    }
  ];
}

function absoluteApiUrl(url: string | undefined) {
  if (!url) {
    return null;
  }
  return url.startsWith("http") ? url : `${API_BASE_URL}${url}`;
}

function withLiveSnowParams(url: string | null, adjustments: LiveSnowAdjustments, layerId: string | undefined) {
  if (!url || layerId === "baseline_depth") {
    return url;
  }
  const separator = url.includes("?") ? "&" : "?";
  return `${url}${separator}solarMeltIn=${adjustments.solarMeltIn}&canopyMeltIn=${adjustments.canopyMeltIn}&elevationAdjustIn=${adjustments.elevationAdjustIn}`;
}

function legendClass(colorRamp: string | undefined) {
  switch (colorRamp) {
    case "snow":
      return "bg-gradient-to-r from-[#f7fafc] via-[#66a4d6] to-[#144a80]";
    case "snow_depth":
      return "snow-depth-legend";
    default:
      return "bg-stone-300";
  }
}

function SnowInspectValues({ inspect }: { inspect: SnowInspectResult }) {
  return (
    <div className="mt-2 grid grid-cols-2 gap-x-3 gap-y-1 text-xs text-moraine">
      <span>Probability: {formatValue(inspect.snowProbability)}</span>
      <span>Class: {inspect.snowBinary === null ? "nodata" : inspect.snowBinary ? "snow" : "no snow"}</span>
      <span>Modeled: {formatValue(inspect.snowDepthIn, " in")}</span>
      <span>Baseline: {formatInchesFromCm(inspect.baselineSnowDepthCm)}</span>
      <span>SWE: {formatValue(inspect.sweCm, " cm")}</span>
      <span>Solar subtracted: {formatValue(inspect.liveAdjustmentAmounts?.solarMeltIn, " in")}</span>
      <span>Canopy subtracted: {formatValue(inspect.liveAdjustmentAmounts?.canopyMeltIn, " in")}</span>
      <span>Elevation subtracted: {formatValue(inspect.liveAdjustmentAmounts?.elevationMeltIn, " in")}</span>
      <span>Elevation: {formatFeetFromMeters(inspect.terrain.elevationM)}</span>
      <span>Northness: {formatValue(inspect.terrain.northness)}</span>
      <span>Solar: {formatValue(inspect.terrain.solarExposure)}</span>
      <span>Canopy: {formatValue(inspect.terrain.canopyPct, "%")}</span>
    </div>
  );
}

function formatValue(value: number | null | undefined, suffix = "") {
  return value === null || value === undefined ? "nodata" : `${value.toFixed(2)}${suffix}`;
}

function formatInchesFromCm(value: number | null | undefined) {
  return value === null || value === undefined ? "nodata" : `${(value / 2.54).toFixed(1)} in`;
}

function formatFeetFromMeters(value: number | null | undefined) {
  return value === null || value === undefined ? "nodata" : `${(value * 3.28084).toFixed(0)} ft`;
}
