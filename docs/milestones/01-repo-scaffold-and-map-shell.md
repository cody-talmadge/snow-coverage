# Milestone 1: Repo Scaffold And Map Shell

## Goal

Establish the project foundation for the Mt. Hood snow coverage app: a pnpm monorepo, React/MapLibre frontend, FastAPI backend, shared documentation, one-command local development, and a basic map centered on Mt. Hood.

This milestone intentionally does not ingest or compute real snow, terrain, canopy, trail, road, station, or raster data.

## Deliverables

- Root pnpm workspace with `apps/web` and `apps/api`.
- Vite, React, TypeScript, Tailwind, and MapLibre frontend shell.
- FastAPI backend with local CORS support.
- Full-screen map centered near `[-121.6959, 45.3735]` at zoom `10`.
- Configurable `VITE_MAP_STYLE_URL`, with an OpenStreetMap raster fallback for local development only.
- Visible map attribution control.
- Status panel that reads backend metadata and displays `No model run yet` for the stub response.
- Legend placeholder for future snow probability layers.
- Local data directory placeholder and ignored future cache/output folders.
- Smoke tests for frontend rendering and backend endpoint shapes.

## Public Interfaces

### Frontend Environment

- `VITE_API_BASE_URL`: defaults to `http://127.0.0.1:8000`.
- `VITE_MAP_STYLE_URL`: optional MapLibre style URL. When omitted, the frontend uses a development-only OSM raster fallback.

### Backend Environment

- `API_ALLOWED_ORIGINS`: comma-separated local frontend origins. Defaults to `http://localhost:5173,http://127.0.0.1:5173`.
- `API_HOST` and `API_PORT`: documented for local configuration, while the root `pnpm dev:api` script runs on `127.0.0.1:8000`.

### Backend Endpoints

- `GET /health`
- `GET /api/metadata/latest`

The metadata endpoint returns a stable no-run payload:

```json
{
  "region": "Mt. Hood pilot area",
  "modelVersion": "not-run",
  "runTimestamp": null,
  "dataFreshness": "No model run yet",
  "sources": []
}
```

## Verification

- `pnpm test` runs the frontend Vitest smoke tests and backend pytest tests after dependencies are installed.
- Manual verification: `pnpm dev`, then open `http://localhost:5173`.
- Confirm the map opens on Mt. Hood, the app status panel is visible, the legend placeholder is visible, and map attribution is visible.
- Check both desktop and mobile viewport widths.

## Notes For Milestone 2

- Add static pilot bounds and data manifest under a dedicated pipeline package or backend-adjacent Python module.
- Use `data/cache`, `data/raw`, `data/processed`, and `data/runs` for ignored local inputs and outputs.
- Keep production basemap selection separate from data ingestion; the current fallback is only a development convenience.

