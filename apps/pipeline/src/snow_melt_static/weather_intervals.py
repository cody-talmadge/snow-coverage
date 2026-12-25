"""Select complete weather coverage without double-counting accumulated precipitation.

All periods are half-open: precipitation belongs to [start, end). Input
accumulations are apportioned uniformly when a source boundary splits a period.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from itertools import pairwise
from typing import Any


@dataclass(frozen=True)
class WeatherInterval:
    start: datetime
    end: datetime
    issue_time: datetime
    source: str
    temperature_c: Any
    precipitation_mm: Any
    available_time: datetime | None = None
    reference_elevation_m: Any | None = None
    load_fields: Callable[[], tuple[Any, Any, Any]] | None = None

    def resolved(self):
        if self.load_fields is None:
            return self
        temperature, precipitation, reference = self.load_fields()
        return replace(
            self,
            temperature_c=temperature,
            precipitation_mm=precipitation,
            reference_elevation_m=reference,
            load_fields=None,
        )

    def __post_init__(self) -> None:
        if any(t.utcoffset() is None for t in (self.start, self.end, self.issue_time)):
            raise ValueError("weather times must be timezone-aware")
        if self.available_time is not None and self.available_time.utcoffset() is None:
            raise ValueError("weather availability time must be timezone-aware")
        if self.end <= self.start:
            raise ValueError("weather interval must have positive duration")
        if self.load_fields is None and (
            self.temperature_c is None or self.precipitation_mm is None
        ):
            raise ValueError("weather interval requires both temperature and precipitation")


class MissingWeatherError(ValueError):
    def __init__(self, start: datetime, end: datetime) -> None:
        self.start = start
        self.end = end
        super().__init__(f"No complete weather covers {start.isoformat()} to {end.isoformat()}")


def select_elapsed_weather(
    start: datetime,
    end: datetime,
    analyses: list[WeatherInterval],
    forecasts: list[WeatherInterval],
) -> list[WeatherInterval]:
    """Prefer complete analyses, then the newest forecast available at each instant.

    Forecasts issued after the interval starts are ineligible: they cannot be
    a saved forecast for that elapsed time. The caller must supply only fields
    whose spatial coverage and units have already been validated.
    """
    if start.utcoffset() is None or end.utcoffset() is None:
        raise ValueError("coverage times must be timezone-aware")
    if end < start:
        raise ValueError("coverage end precedes start")
    candidates = analyses + forecasts
    boundaries = {start, end}
    for item in candidates:
        if item.start < end and item.end > start:
            boundaries.add(max(start, item.start))
            boundaries.add(min(end, item.end))
    for item in forecasts:
        for instant in (item.issue_time, item.available_time or item.issue_time):
            if item.start < end and item.end > start and start < instant < end:
                boundaries.add(instant)
    points = sorted(boundaries)
    selected = []
    for begin, finish in pairwise(points):
        observed = [item for item in analyses if item.start <= begin and item.end >= finish]
        saved = [
            item
            for item in forecasts
            if item.start <= begin
            and item.end >= finish
            and item.issue_time <= begin
            and (item.available_time or item.issue_time) <= begin
        ]
        choices = observed or saved
        if not choices:
            raise MissingWeatherError(begin, finish)
        chosen = max(
            choices, key=lambda item: (item.issue_time, item.available_time or item.issue_time)
        )
        chosen = chosen.resolved()
        fraction = (finish - begin).total_seconds() / (chosen.end - chosen.start).total_seconds()
        selected.append(
            replace(
                chosen,
                start=begin,
                end=finish,
                precipitation_mm=chosen.precipitation_mm * fraction,
            )
        )
    return selected


def select_elapsed_weather_with_assumptions(
    start: datetime,
    end: datetime,
    analyses: list[WeatherInterval],
    forecasts: list[WeatherInterval],
    neutral_temperature: Any,
) -> list[WeatherInterval]:
    """Fill uncovered elapsed weather with nearby temperature and no QPF.

    Complete analyses and eligible saved forecasts retain the normal selection
    rules. Only uncovered spans use an explicit assumption, so elapsed weather
    gaps do not prevent a limited persistence forecast from being published.
    """
    result: list[WeatherInterval] = []
    cursor = start
    while cursor < end:
        try:
            result.extend(select_elapsed_weather(cursor, end, analyses, forecasts))
            break
        except MissingWeatherError as missing:
            if missing.start > cursor:
                result.extend(select_elapsed_weather(cursor, missing.start, analyses, forecasts))
            midpoint = missing.start + (missing.end - missing.start) / 2
            nearby = min(
                analyses,
                key=lambda item: min(
                    abs((item.start - midpoint).total_seconds()),
                    abs((item.end - midpoint).total_seconds()),
                ),
                default=None,
            )
            temperature = nearby.temperature_c if nearby is not None else neutral_temperature
            issue_time = nearby.issue_time if nearby is not None else missing.start
            result.append(
                WeatherInterval(
                    missing.start,
                    missing.end,
                    issue_time,
                    "forecast assumption (nearby or neutral temperature; zero precipitation)",
                    temperature,
                    temperature * 0,
                    nearby.available_time if nearby is not None else missing.start,
                    nearby.reference_elevation_m if nearby is not None else None,
                )
            )
            cursor = missing.end
    return result


def select_future_weather(
    start: datetime,
    end: datetime,
    current_forecasts: list[WeatherInterval],
    saved_forecasts: list[WeatherInterval],
) -> list[WeatherInterval]:
    """Prefer current NDFD, then saved data, bridging holes through the horizon.

    Saved inputs must have been issued and available before the current run. If
    weather is missing but later forecast intervals exist, bridge that gap with
    zero precipitation and the next available forecast temperature. If all
    forecast data ends early, extend through the requested horizon with the
    last available temperature and zero precipitation. Both assumptions are
    visible in provenance.
    """
    if start.utcoffset() is None or end.utcoffset() is None:
        raise ValueError("coverage times must be timezone-aware")
    if end < start:
        raise ValueError("coverage end precedes start")

    saved = [
        item
        for item in saved_forecasts
        if item.issue_time <= start and (item.available_time or item.issue_time) <= start
    ]
    boundaries = {start, end}
    for item in current_forecasts + saved:
        if item.start < end and item.end > start:
            boundaries.add(max(start, item.start))
            boundaries.add(min(end, item.end))

    all_forecasts = current_forecasts + saved
    ordered_boundaries = sorted(boundaries)
    selected: list[WeatherInterval] = []
    for begin, finish in pairwise(ordered_boundaries):
        current = [item for item in current_forecasts if item.start <= begin and item.end >= finish]
        previous = [item for item in saved if item.start <= begin and item.end >= finish]
        choices = [(item, False) for item in current] or [(item, True) for item in previous]
        if not choices:
            later = [item for item in all_forecasts if item.start >= finish]
            if not later:
                earlier = [item for item in all_forecasts if item.end <= begin]
                if not earlier:
                    break
                next_weather = max(earlier, key=lambda item: item.end).resolved()
                selected.append(
                    WeatherInterval(
                        begin,
                        finish,
                        next_weather.issue_time,
                        "forecast assumption (last available temperature; zero precipitation)",
                        next_weather.temperature_c,
                        next_weather.precipitation_mm * 0,
                        next_weather.available_time,
                        next_weather.reference_elevation_m,
                    )
                )
                continue
            next_weather = min(later, key=lambda item: item.start).resolved()
            selected.append(
                WeatherInterval(
                    begin,
                    finish,
                    next_weather.issue_time,
                    "forecast gap assumption (zero precipitation; next available temperature)",
                    next_weather.temperature_c,
                    next_weather.precipitation_mm * 0,
                    next_weather.available_time,
                    next_weather.reference_elevation_m,
                )
            )
            continue
        item, from_saved = max(
            choices,
            key=lambda choice: (
                choice[0].issue_time,
                choice[0].available_time or choice[0].issue_time,
            ),
        )
        item = item.resolved()
        fraction = (finish - begin).total_seconds() / (item.end - item.start).total_seconds()
        source = f"{item.source} (saved forecast)" if from_saved else item.source
        selected.append(
            replace(
                item,
                start=begin,
                end=finish,
                source=source,
                precipitation_mm=item.precipitation_mm * fraction,
            )
        )
    return selected
