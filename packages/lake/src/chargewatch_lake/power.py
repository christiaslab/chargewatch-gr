"""AC/DC class and power band of a charge point, from its static connectors."""

from __future__ import annotations

import json
import math
from typing import Any

_AC_POWER_TYPES = frozenset({"AC_1_PHASE", "AC_2_PHASE", "AC_2_PHASE_SPLIT", "AC_3_PHASE"})


def classify_power_band(max_power_kw: float | None) -> str:
    """Bucket connector max power (kW) into the bands defined in docs/data-notes.md."""
    if max_power_kw is None or not math.isfinite(max_power_kw) or max_power_kw <= 0:
        return "UNKNOWN"
    if max_power_kw <= 7.4:
        return "<=7.4kW"
    if max_power_kw <= 22.0:
        return "7.4-22kW"
    if max_power_kw <= 50.0:
        return "22-50kW"
    if max_power_kw <= 150.0:
        return "50-150kW"
    return ">150kW"


def _positive_float(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int | float):
        f = float(value)
        return f if math.isfinite(f) and f > 0 else None
    return None


def classify_power(connectors_json: str | None) -> tuple[str, float | None, str]:
    """Derive ``(power_class, max_power_kw, power_band)`` from static ``connectors_json``."""
    if not connectors_json:
        return "UNKNOWN", None, "UNKNOWN"
    try:
        parsed = json.loads(connectors_json)
    except ValueError:
        return "UNKNOWN", None, "UNKNOWN"
    if not isinstance(parsed, list):
        return "UNKNOWN", None, "UNKNOWN"

    seen_ac = False
    seen_dc = False
    max_kw: float | None = None

    for item in parsed:
        if not isinstance(item, dict):
            continue
        raw_pt = item.get("power_type")
        pt = raw_pt.strip().upper() if isinstance(raw_pt, str) and raw_pt.strip() else None
        if pt == "DC":
            seen_dc = True
        elif pt in _AC_POWER_TYPES:
            seen_ac = True

        kw: float | None = None
        mep = _positive_float(item.get("max_electric_power"))
        if mep is not None:
            kw = mep / 1000.0
        else:
            volts = _positive_float(item.get("max_voltage"))
            amps = _positive_float(item.get("max_amperage"))
            if volts is not None and amps is not None:
                factor = math.sqrt(3.0) if pt == "AC_3_PHASE" else 1.0
                kw = (factor * volts * amps) / 1000.0

        if kw is not None and (max_kw is None or kw > max_kw):
            max_kw = kw

    if seen_ac and seen_dc:
        power_class = "MIXED"
    elif seen_dc:
        power_class = "DC"
    elif seen_ac:
        power_class = "AC"
    else:
        power_class = "UNKNOWN"

    rounded_kw = round(max_kw, 2) if max_kw is not None else None
    return power_class, rounded_kw, classify_power_band(rounded_kw)
