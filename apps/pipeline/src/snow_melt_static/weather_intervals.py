"""Select complete weather coverage without double-counting accumulated precipitation.

All periods are half-open: precipitation belongs to [start, end). Input
accumulations are apportioned uniformly when a source boundary splits a period.
"""

from __future__ import annotations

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

    def __post_init__(self) -> None:
        if any(t.utcoffset() is None for t in (self.start, self.end, self.issue_time)):
            raise ValueError("weather times must be timezone-aware")
        if self.available_time is not None and self.available_time.utcoffset() is None:
            raise ValueError("weather availability time must be timezone-aware")
        if self.end <= self.start:
            raise ValueError("weather interval must have positive duration")
        if self.temperature_c is None or self.precipitation_mm is None:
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


def select_future_weather(
    start: datetime,
    end: datetime,
    current_forecasts: list[WeatherInterval],
    saved_forecasts: list[WeatherInterval],
) -> list[WeatherInterval]:
    """Prefer the latest NDFD data, filling only covered gaps from saved runs.

    The return value is the contiguous prefix beginning at ``start``. A missing
    interval ends the sequence; later weather is never stitched across a gap.
    Saved inputs must have been issued and available before the current run.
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

    selected: list[WeatherInterval] = []
    for begin, finish in pairwise(sorted(boundaries)):
        current = [
            item for item in current_forecasts if item.start <= begin and item.end >= finish
        ]
        previous = [item for item in saved if item.start <= begin and item.end >= finish]
        choices = [(item, False) for item in current] or [(item, True) for item in previous]
        if not choices:
            break
        item, from_saved = max(
            choices,
            key=lambda choice: (
                choice[0].issue_time,
                choice[0].available_time or choice[0].issue_time,
            ),
        )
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
