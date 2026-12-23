from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import subprocess
import threading
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response
from jwt import PyJWKClient
from jwt.exceptions import PyJWKClientError, PyJWTError
from pydantic import BaseModel, ConfigDict, Field, model_validator

from snow_melt_api.cloud_run_jobs import acquire_job_lock, invoke_fixed_job, release_job_lock
from snow_melt_api.config import get_allowed_origins, get_control_root, get_data_root
from snow_melt_api.snow_layers import admin_preview_inspect, admin_preview_tile_response, latest_run

router = APIRouter(prefix="/api/admin", tags=["admin"])
COOKIE_NAME = "snow_admin_session"
SESSION_SECONDS = 8 * 60 * 60
CONFIG_LOCK = threading.Lock()
JOB_LOCK = threading.Lock()
REGION = os.getenv("SNOW_MELT_REGION", "mt_hood").strip() or "mt_hood"


def utc_now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class AdminLogin(BaseModel):
    password: str = Field(min_length=1, max_length=4096)


class ModelConfigInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    binary_threshold: float = Field(ge=0, le=1)
    depth_to_swe_multiplier: float = Field(ge=0, le=20)
    depth_probability_ramp_cm: list[float] = Field(min_length=2, max_length=2)
    swe_probability_ramp_cm: list[float] = Field(min_length=2, max_length=2)
    solar_max_reduction: float = Field(ge=0, le=0.85)
    aspect_southness_max_reduction: float = Field(ge=0, le=0.5)
    elevation_retention_per_1000m: float = Field(ge=-0.5, le=0.5)
    canopy_marginal_max_reduction: float = Field(ge=0, le=0.5)

    @model_validator(mode="after")
    def validate_ramps(self):
        for name in ("depth_probability_ramp_cm", "swe_probability_ramp_cm"):
            ramp = getattr(self, name)
            if any(value < 0 or value > 1000 for value in ramp) or ramp[1] <= ramp[0]:
                raise ValueError(f"{name} must be an increasing range between 0 and 1000 cm")
        return self


class ForecastConfigInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    lapse_rate_c_per_km: float = Field(ge=0, le=12)
    snow_to_liquid_ratio: float = Field(ge=1, le=30)
    temperature_index_melt_mm_swe_per_c_day: float = Field(ge=0, le=20)
    solar_melt_increase: float = Field(default=0, ge=0, le=1)
    south_facing_melt_increase: float = Field(default=0, ge=0, le=1)
    canopy_melt_reduction: float = Field(default=0, ge=0, le=1)
    frame_interval_hours: int = Field(ge=1, le=24)
    forecast_horizon_hours: int = Field(ge=1, le=168)

    @model_validator(mode="after")
    def validate_sequence(self):
        if self.forecast_horizon_hours % self.frame_interval_hours:
            raise ValueError("forecast_horizon_hours must be divisible by frame_interval_hours")
        if self.forecast_horizon_hours // self.frame_interval_hours > 14:
            raise ValueError("Forecast sequences may contain at most 14 future frames")
        return self


class PreviewInspectRequest(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    config: ModelConfigInput


def _admin_password() -> str:
    return os.getenv("API_ADMIN_PASSWORD", "")


def _session_secret() -> bytes:
    return os.getenv("API_ADMIN_SESSION_SECRET", "").encode("utf-8")


def _session_signature(timestamp: str) -> str:
    return hmac.new(_session_secret(), timestamp.encode("ascii"), hashlib.sha256).hexdigest()


def _require_setup() -> None:
    if len(_admin_password()) < 16 or len(_session_secret()) < 32:
        raise HTTPException(status_code=503, detail="Admin access is not configured on this server")


def _require_cloudflare_access(request: Request) -> None:
    team_domain = os.getenv("CF_ACCESS_TEAM_DOMAIN", "").strip().rstrip("/")
    audience = os.getenv("CF_ACCESS_AUDIENCE", "").strip()
    production = os.getenv("API_ENV", "").lower() in {"production", "prod"}
    if not team_domain and not audience and not production:
        return
    if not team_domain or not audience:
        raise HTTPException(status_code=503, detail="Cloudflare Access validation is not configured")
    if not team_domain.startswith("https://"):
        team_domain = f"https://{team_domain}"
    token = request.headers.get("Cf-Access-Jwt-Assertion")
    if not token:
        raise HTTPException(status_code=403, detail="Cloudflare Access token is required")
    try:
        jwks = PyJWKClient(f"{team_domain}/cdn-cgi/access/certs")
        signing_key = jwks.get_signing_key_from_jwt(token)
        claims = jwt_decode_access_token(token, signing_key.key, team_domain, audience)
    except PyJWKClientError as exc:
        raise HTTPException(status_code=503, detail="Unable to retrieve Cloudflare Access signing keys") from exc
    except PyJWTError as exc:
        raise HTTPException(status_code=403, detail="Cloudflare Access token is invalid or expired") from exc

    allowed = {
        value.strip().lower()
        for value in os.getenv("API_ADMIN_ALLOWLIST", "").split(",")
        if value.strip()
    }
    email = str(claims.get("email", "")).lower()
    if not allowed or email not in allowed:
        raise HTTPException(status_code=403, detail="Cloudflare Access identity is not an admin")


def jwt_decode_access_token(token: str, key: Any, issuer: str, audience: str) -> dict[str, Any]:
    from jwt import decode

    return decode(
        token,
        key=key,
        algorithms=["RS256"],
        audience=audience,
        issuer=issuer,
        options={"require": ["exp", "iss", "aud"]},
    )


def require_admin(
    request: Request,
    snow_admin_session: str | None = Cookie(default=None, alias=COOKIE_NAME),
) -> None:
    _require_setup()
    _require_cloudflare_access(request)
    if not snow_admin_session:
        raise HTTPException(status_code=401, detail="Admin sign-in required")
    parts = snow_admin_session.split(".", 1)
    if len(parts) != 2 or not parts[0].isdigit():
        raise HTTPException(status_code=401, detail="Admin session is invalid")
    timestamp, signature = parts
    age = int(time.time()) - int(timestamp)
    if age < 0 or age > SESSION_SECONDS or not hmac.compare_digest(signature, _session_signature(timestamp)):
        raise HTTPException(status_code=401, detail="Admin session has expired")


def _config_dir() -> Path:
    return get_control_root() / "admin" / "model-configs"


def _default_config() -> dict[str, Any]:
    configured_dir = os.getenv("SNOW_MELT_MODEL_CONFIG_DIR", "").strip()
    config_dir = (
        Path(configured_dir).expanduser()
        if configured_dir
        else Path(__file__).resolve().parents[3] / "pipeline" / "model_configs"
    )
    path = config_dir / "snow-heuristic-v0.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _current_config() -> dict[str, Any]:
    directory = _config_dir()
    latest_path = directory / "latest.json"
    if not latest_path.exists():
        return _default_config()
    latest = json.loads(latest_path.read_text(encoding="utf-8"))
    version = latest.get("version")
    if not isinstance(version, str) or not re.fullmatch(r"config-[0-9]{4,}", version):
        raise HTTPException(status_code=500, detail="Latest model configuration pointer is invalid")
    path = directory / f"{version}.json"
    config = json.loads(path.read_text(encoding="utf-8"))
    if config.get("version") != version:
        raise HTTPException(status_code=500, detail="Latest model configuration is invalid")
    return config


def _forecast_config_dir() -> Path:
    return get_control_root() / "admin" / "forecast-configs"


def _default_forecast_config() -> dict[str, Any]:
    configured_dir = os.getenv("SNOW_MELT_MODEL_CONFIG_DIR", "").strip()
    config_dir = (
        Path(configured_dir).expanduser()
        if configured_dir
        else Path(__file__).resolve().parents[3] / "pipeline" / "model_configs"
    )
    path = config_dir / "snow-forecast-v0.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _current_forecast_config() -> dict[str, Any]:
    directory = _forecast_config_dir()
    latest_path = directory / "latest.json"
    if not latest_path.exists():
        return _default_forecast_config()
    version = json.loads(latest_path.read_text(encoding="utf-8")).get("version")
    if not isinstance(version, str) or not re.fullmatch(r"forecast-config-[0-9]{4,}", version):
        raise HTTPException(status_code=500, detail="Latest forecast configuration pointer is invalid")
    config = json.loads((directory / f"{version}.json").read_text(encoding="utf-8"))
    if config.get("version") != version:
        raise HTTPException(status_code=500, detail="Latest forecast configuration is invalid")
    return {**_default_forecast_config(), **config}


def _safe_manifest_path(run_dir: Path) -> Path | None:
    path = run_dir / "run_manifest.json"
    return path if path.is_file() else None


def _first_value(objects: list[dict[str, Any]], keys: tuple[str, ...]) -> Any:
    for item in objects:
        for key in keys:
            value = item.get(key)
            if value:
                return value
    return None


def _run_history_record(run_dir: Path, manifest: dict[str, Any]) -> dict[str, Any]:
    sources = manifest.get("sources", [])
    sources = sources if isinstance(sources, list) else []
    forecast = manifest.get("forecast")
    forecast = forecast if isinstance(forecast, dict) else {}
    nws = manifest.get("nws")
    nws = nws if isinstance(nws, dict) else {}
    run_type = str(
        manifest.get("run_type") or manifest.get("runType") or manifest.get("product_type") or ""
    ).lower()
    mode = str(manifest.get("source_mode") or "").lower()
    is_forecast = (
        "forecast" in run_type
        or "forecast" in mode
        or bool(forecast)
        or bool(manifest.get("forecast_sequence"))
    )
    nws_sources = [
        source for source in sources
        if isinstance(source, dict)
        and any(token in str(source.get(key, "")).lower() for key in ("name", "source_id", "url", "source_url") for token in ("nws", "weather.gov"))
    ]
    if nws_sources:
        is_forecast = True
    config_snapshot = manifest.get("forecast_config")
    config_snapshot = config_snapshot if isinstance(config_snapshot, dict) else {}
    sequence_data = manifest.get("forecast_sequence") or manifest.get("sequence") or forecast.get("sequence")
    sequence = sequence_data if isinstance(sequence_data, dict) else {}
    frames = sequence.get("frames") or forecast.get("frames")
    if isinstance(sequence_data, list):
        frames = sequence_data
    if not sequence and isinstance(frames, list):
        sequence = {"frame_count": len(frames)}
    issue_time = _first_value(
        [forecast, nws, manifest],
        ("issue_time", "issued_at", "nws_issue_time", "forecast_issue_time", "issue_timestamp"),
    )
    update_time = _first_value(
        [forecast, nws, manifest],
        ("updated_at", "update_time", "nws_updated_at", "forecast_updated_at", "updated_timestamp"),
    )
    if issue_time is None and nws_sources:
        issue_time = _first_value(nws_sources, ("source_timestamp", "issue_time", "issued_at"))
    retrieved_time = _first_value(
        [nws, forecast, manifest, *nws_sources],
        ("retrieval_timestamp", "retrieved_at"),
    )
    return {
        "runId": run_dir.name,
        "runTimestamp": manifest.get("run_timestamp"),
        "requestedDate": manifest.get("requested_date"),
        "runType": "forecast" if is_forecast else "current_snow",
        "sourceMode": manifest.get("source_mode"),
        "modelVersion": manifest.get("model_version"),
        "configVersion": manifest.get("model_config_version"),
        "forecastConfigVersion": manifest.get("forecast_config_version") or config_snapshot.get("version"),
        "nwsIssueTime": issue_time,
        "nwsUpdatedAt": update_time,
        "nwsRetrievedAt": retrieved_time,
        "sequence": {
            "frameCount": sequence.get("frame_count") or sequence.get("frameCount"),
            "startValidTime": sequence.get("start_valid_time") or sequence.get("startValidTime"),
            "endValidTime": sequence.get("end_valid_time") or sequence.get("endValidTime"),
        } if is_forecast else None,
        "sources": [
            {
                "name": source.get("name") or source.get("source_id"),
                "sourceTimestamp": source.get("source_timestamp"),
                "retrievedAt": source.get("retrieval_timestamp") or source.get("retrieved_at"),
            }
            for source in sources if isinstance(source, dict)
        ],
    }


def _recent_runs() -> list[dict[str, Any]]:
    root = get_data_root() / "runs" / REGION
    if not root.is_dir():
        return []
    manifests: list[dict[str, Any]] = []
    for manifest_path in root.rglob("run_manifest.json"):
        run_dir = manifest_path.parent
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        manifests.append(_run_history_record(run_dir, manifest))
    manifests.sort(key=lambda item: str(item.get("runTimestamp") or ""), reverse=True)
    return manifests[:20]


def _static_sources() -> dict[str, Any]:
    manifest_path = get_data_root() / "processed" / "static" / REGION / "static_manifest.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"generatedAt": None, "sources": []}
    return {
        "generatedAt": manifest.get("generated_timestamp"),
        "sources": [
            {
                "name": source.get("source_id"),
                "retrievedAt": source.get("retrieval_timestamp"),
                "sourceTimestamp": source.get("source_timestamp"),
                "url": source.get("source_url"),
            }
            for source in manifest.get("sources", [])
        ],
    }


@router.get("/access")
def admin_access(request: Request, response: Response) -> dict[str, bool]:
    _require_setup()
    _require_cloudflare_access(request)
    response.headers["Cache-Control"] = "private, no-store"
    return {"authenticated": True}


@router.post("/login")
def admin_login(body: AdminLogin, request: Request, response: Response) -> dict[str, bool]:
    _require_setup()
    _require_cloudflare_access(request)
    origin = request.headers.get("origin")
    if origin and origin not in get_allowed_origins():
        raise HTTPException(status_code=403, detail="Origin is not allowed")
    if not hmac.compare_digest(body.password, _admin_password()):
        raise HTTPException(status_code=401, detail="Password is incorrect")
    timestamp = str(int(time.time()))
    response.set_cookie(
        COOKIE_NAME,
        f"{timestamp}.{_session_signature(timestamp)}",
        httponly=True,
        secure=os.getenv("API_ADMIN_COOKIE_SECURE", "true").lower() not in {"0", "false", "no"},
        samesite="strict",
        max_age=SESSION_SECONDS,
        path="/api/admin",
    )
    return {"authenticated": True}


@router.get("/session")
def admin_session(_admin: None = Depends(require_admin)) -> dict[str, bool]:
    return {"authenticated": True}


@router.post("/logout")
def admin_logout(response: Response, _admin: None = Depends(require_admin)) -> dict[str, bool]:
    response.delete_cookie(COOKIE_NAME, path="/api/admin", httponly=True, samesite="strict")
    return {"authenticated": False}


@router.get("/overview")
def admin_overview(_admin: None = Depends(require_admin)) -> dict[str, Any]:
    runs = _recent_runs()
    return {
        "runs": runs,
        "latestRun": runs[0] if runs else None,
        "staticSources": _static_sources(),
        "checkedAt": datetime.now(UTC).isoformat(),
    }


@router.get("/config")
def get_admin_config(_admin: None = Depends(require_admin)) -> dict[str, Any]:
    return _current_config()


@router.put("/config")
def save_admin_config(
    body: ModelConfigInput,
    _admin: None = Depends(require_admin),
) -> dict[str, Any]:
    directory = _config_dir()
    directory.mkdir(parents=True, exist_ok=True)
    return _save_immutable_config(directory, "config", "snow-heuristic-v0", body.model_dump())


@router.get("/forecast-config")
def get_forecast_config(_admin: None = Depends(require_admin)) -> dict[str, Any]:
    return _current_forecast_config()


@router.put("/forecast-config")
def save_forecast_config(
    body: ForecastConfigInput,
    _admin: None = Depends(require_admin),
) -> dict[str, Any]:
    directory = _forecast_config_dir()
    directory.mkdir(parents=True, exist_ok=True)
    return _save_immutable_config(directory, "forecast-config", "snow-forecast-v0", body.model_dump())


def _save_immutable_config(
    directory: Path,
    prefix: str,
    model_version: str,
    values: dict[str, Any],
) -> dict[str, Any]:
    with CONFIG_LOCK:
        versions = [
            int(match.group(1))
            for path in directory.glob(f"{prefix}-*.json")
            if (match := re.fullmatch(rf"{re.escape(prefix)}-([0-9]{{4,}})\.json", path.name))
        ]
        version = f"{prefix}-{max(versions, default=0) + 1:04d}"
        config = {
            **values,
            "version": version,
            "model_version": model_version,
            "saved_at": datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        }
        version_path = directory / f"{version}.json"
        temporary_version_path = directory / f".{version}.json.tmp"
        temporary_version_path.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
        temporary_version_path.replace(version_path)
        temporary_latest_path = directory / ".latest.json.tmp"
        temporary_latest_path.write_text(json.dumps({"version": version}, indent=2) + "\n", encoding="utf-8")
        temporary_latest_path.replace(directory / "latest.json")
    return config


@router.get("/preview/tiles/{z}/{x}/{y}.png")
def admin_preview_tile(
    z: int,
    x: int,
    y: int,
    draft: str,
    _admin: None = Depends(require_admin),
):
    if z < 0 or z > 18 or x < 0 or y < 0 or x >= 2**z or y >= 2**z or len(draft) > 4096:
        raise HTTPException(status_code=422, detail="Preview tile request is invalid")
    try:
        config = ModelConfigInput.model_validate_json(draft).model_dump()
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Draft current model config is invalid") from exc
    return admin_preview_tile_response(get_data_root(), z, x, y, config)


@router.get("/preview/status")
def admin_preview_status(_admin: None = Depends(require_admin)) -> dict[str, Any]:
    run = latest_run(get_data_root())
    if run is None:
        return {"available": False, "reason": "No published current run is available."}
    manifest, run_dir = run
    if not (run_dir / "snow_depth_snodas_30m.tif").is_file():
        return {"available": False, "reason": "The current run predates draft preview inputs. Generate and publish once to create them."}
    return {"available": True, "baseRunId": manifest.get("run_id")}


@router.post("/preview/inspect")
def admin_preview_point(
    body: PreviewInspectRequest,
    _admin: None = Depends(require_admin),
) -> dict[str, Any]:
    return admin_preview_inspect(get_data_root(), body.lat, body.lon, body.config.model_dump())


def _jobs_dir() -> Path:
    return get_control_root() / "admin" / "jobs"


def _write_job(job: dict[str, Any]) -> None:
    directory = _jobs_dir()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{job['job_id']}.json"
    temporary = directory / f".{job['job_id']}.json.tmp"
    temporary.write_text(json.dumps(job, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def _load_jobs() -> list[dict[str, Any]]:
    directory = _jobs_dir()
    if not directory.exists():
        return []
    jobs = []
    for path in directory.glob("[0-9a-f]*.json"):
        if not re.fullmatch(r"[0-9a-f]{32}\.json", path.name):
            continue
        try:
            job = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if job.get("status") in {"queued", "running"}:
            pid = job.get("pid")
            if job.get("status") == "running" and isinstance(pid, int):
                try:
                    os.kill(pid, 0)
                except OSError:
                    job.update({"status": "failure", "finished_at": utc_now(), "error": "Job process stopped before reporting completion."})
                    _write_job(job)
            elif (
                job.get("status") == "queued"
                and not job.get("cloud_run_operation")
                and time.time() - float(job.get("created_epoch", 0)) > 120
            ):
                job.update({"status": "failure", "finished_at": utc_now(), "error": "Queued job did not start before the API process stopped."})
                _write_job(job)
        jobs.append(job)
    jobs.sort(key=lambda item: str(item.get("created_at", "")), reverse=True)
    return jobs[:20]


def _pipeline_root() -> Path:
    return Path(__file__).resolve().parents[3] / "pipeline"


def _pipeline_executable() -> Path:
    configured = os.getenv("SNOW_MELT_PIPELINE_PYTHON")
    executable = Path(configured).expanduser() if configured else _pipeline_root() / ".venv" / "bin" / "python"
    if not executable.is_absolute() or not executable.is_file() or not os.access(executable, os.X_OK):
        raise HTTPException(status_code=503, detail="Configure an executable SNOW_MELT_PIPELINE_PYTHON for local jobs")
    # Preserve the virtualenv entrypoint symlink. Resolving it to the base
    # interpreter bypasses the venv's site-packages on macOS.
    return executable


def _pipeline_command() -> list[str]:
    executable = _pipeline_executable()
    return [str(executable), "-m", "snow_melt_static.cli", "publish-sequence", "--region", REGION]


def _run_job(job_id: str) -> None:
    started_monotonic = time.monotonic()
    path = _jobs_dir() / f"{job_id}.json"
    job = json.loads(path.read_text(encoding="utf-8"))
    job.update({"status": "running", "started_at": utc_now()})
    _write_job(job)
    log_path = _jobs_dir() / f"{job_id}.log"
    environment = os.environ.copy()
    environment["API_DATA_ROOT"] = str(get_data_root().resolve())
    environment["SNOW_MELT_CONTROL_ROOT"] = str(get_control_root().resolve())
    environment["SNOW_MELT_MODEL_CONFIG_VERSION"] = job["current_config_version"]
    environment["SNOW_MELT_FORECAST_CONFIG_VERSION"] = job["forecast_config_version"]
    pipeline_source = str(_pipeline_root() / "src")
    environment["PYTHONPATH"] = os.pathsep.join(
        part for part in (pipeline_source, environment.get("PYTHONPATH", "")) if part
    )
    try:
        command = _pipeline_command()
        with log_path.open("wb") as log_file:
            process = subprocess.Popen(
                command,
                cwd=_pipeline_root(),
                env=environment,
                stdin=subprocess.DEVNULL,
                stdout=log_file,
                stderr=subprocess.STDOUT,
                shell=False,
                close_fds=True,
            )
            job["pid"] = process.pid
            _write_job(job)
            exit_code = process.wait()
        job = json.loads(path.read_text(encoding="utf-8"))
        job["finished_at"] = utc_now()
        if exit_code == 0:
            output = log_path.read_text(encoding="utf-8", errors="replace")[-4000:]
            try:
                result = json.loads(output)
            except json.JSONDecodeError:
                result = {"output": output.strip()}
            job.update({"status": "success", "publication": result, "error": None})
        else:
            output = log_path.read_text(encoding="utf-8", errors="replace")[-4000:]
            job.update({"status": "failure", "error": output.strip() or f"Pipeline exited with status {exit_code}."})
    except (
        HTTPException,
        KeyError,
        OSError,
        RuntimeError,
        subprocess.SubprocessError,
        TypeError,
        ValueError,
    ) as exc:
        job = json.loads(path.read_text(encoding="utf-8"))
        job.update({"status": "failure", "finished_at": utc_now(), "error": str(exc)})
    finally:
        job.pop("pid", None)
        job.pop("created_epoch", None)
        job["duration_seconds"] = round(time.monotonic() - started_monotonic, 3)
        _write_job(job)


@router.get("/jobs/capabilities")
def admin_job_capabilities(_admin: None = Depends(require_admin)) -> dict[str, Any]:
    mode = os.getenv("SNOW_MELT_JOB_MODE", "local").lower()
    try:
        _pipeline_executable()
        executable_ready = True
    except HTTPException:
        executable_ready = False
    missing = []
    if not os.getenv("CLOUD_RUN_PROJECT"):
        missing.append("CLOUD_RUN_PROJECT")
    if not os.getenv("CLOUD_RUN_REGION"):
        missing.append("CLOUD_RUN_REGION")
    if not os.getenv("SNOW_MELT_ADMIN_JOB_NAME"):
        missing.append("SNOW_MELT_ADMIN_JOB_NAME")
    if not os.getenv("SNOW_MELT_GCS_CONTROL_BUCKET"):
        missing.append("SNOW_MELT_GCS_CONTROL_BUCKET")
    cloud_ready = mode == "cloud_run" and not missing
    return {
        "mode": mode,
        "localReady": mode == "local" and executable_ready and (_pipeline_root() / "src" / "snow_melt_static" / "cli.py").is_file(),
        "cloudRunReady": cloud_ready,
        "cloudRunMissing": missing,
    }


@router.get("/jobs")
def admin_jobs(_admin: None = Depends(require_admin)) -> dict[str, Any]:
    return {"jobs": _load_jobs()}


@router.post("/recalculate")
def queue_recalculation(_admin: None = Depends(require_admin)) -> dict[str, Any]:
    mode = os.getenv("SNOW_MELT_JOB_MODE", "local").lower()
    if mode not in {"local", "cloud_run"}:
        raise HTTPException(status_code=503, detail="SNOW_MELT_JOB_MODE must be local or cloud_run")
    if mode == "local":
        _pipeline_command()
    current = _current_config()
    forecast = _current_forecast_config()
    with JOB_LOCK:
        active = next((job for job in _load_jobs() if job.get("status") in {"queued", "running"}), None)
        if active:
            raise HTTPException(status_code=409, detail=f"A publish job is already {active['status']}")
        job_id = uuid.uuid4().hex
        job = {
            "job_id": job_id,
            "job_type": "publish_current_and_forecast",
            "status": "queued",
            "created_at": utc_now(),
            "created_epoch": time.time(),
            "current_config_version": current["version"],
            "forecast_config_version": forecast["version"],
            "error": None,
        }
        if mode == "cloud_run":
            try:
                if not acquire_job_lock(job_id):
                    raise HTTPException(status_code=409, detail="A scheduled or on-demand publish job is already active")
                _write_job(job)
                operation = invoke_fixed_job(os.getenv("SNOW_MELT_ADMIN_JOB_NAME", "").strip())
                latest_job = json.loads((_jobs_dir() / f"{job_id}.json").read_text(encoding="utf-8"))
                latest_job["cloud_run_operation"] = operation["name"]
                job = latest_job
            except HTTPException:
                release_job_lock(job_id)
                raise
            except Exception as exc:
                release_job_lock(job_id)
                job.update({"status": "failure", "finished_at": utc_now(), "error": str(exc)})
                _write_job(job)
                raise HTTPException(status_code=503, detail=f"Unable to start the Cloud Run publish job: {exc}") from exc
            _write_job(job)
        else:
            _write_job(job)
            worker = threading.Thread(target=_run_job, args=(job_id,), daemon=True)
            worker.start()
    return {key: value for key, value in job.items() if key != "created_epoch"}
