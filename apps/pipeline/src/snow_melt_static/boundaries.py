from __future__ import annotations

from pathlib import Path

import fiona
from shapely.geometry import shape
from shapely.ops import unary_union


def state_mask(path: Path, state_codes: tuple[str, ...]):
    if not state_codes:
        return None
    selected = []
    with fiona.open(f"zip://{path}") as source:
        for feature in source:
            if feature["properties"].get("STUSPS") in state_codes:
                selected.append(shape(feature["geometry"]))
    if len(selected) != len(state_codes):
        raise ValueError(f"Unable to find all requested state boundaries: {state_codes}")
    return unary_union(selected)
