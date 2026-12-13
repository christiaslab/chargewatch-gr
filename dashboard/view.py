"""Pure presentation helpers for the dashboard: tokens, the hero block, the chart spec and
the table rows. No Streamlit calls, so they are tested directly."""

from __future__ import annotations

import html
from collections.abc import Iterable
from datetime import UTC, datetime

from measures import OperatorMeasures

REPO_URL = "https://github.com/christiaslab/chargewatch-gr"
DATA_NOTES_URL = f"{REPO_URL}/blob/main/docs/data-notes.md"
BAR_STEP_PX = 28  # one band per operator; the bar itself is capped at 16 px inside it

# Chart and text tokens, one set per mode: one sequential hue, checked for contrast and
# lightness against each surface. The bar colour is never used for text.
TOKENS = {
    "light": {
        "ink": "#191919",
        "ink_2": "#666666",
        "grid": "#e7e7e7",
        "axis": "#c2c2c2",
        "bar": "#257de0",
    },
    "dark": {
        "ink": "#efefef",
        "ink_2": "#9c9c9c",
        "grid": "#303030",
        "axis": "#474747",
        "bar": "#338ced",
    },
}


def percent(share: float | None, digits: int = 1) -> str:
    return "n/a" if share is None else f"{share:.{digits}%}"


def hours(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.1f} h"


def ratio(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.2f}"


def _utc(dt: datetime) -> datetime:
    return dt.astimezone(UTC) if dt.tzinfo is not None else dt


def hero(
    national: OperatorMeasures, operators: int, fetched_at: datetime, t: dict[str, str]
) -> str:
    """The one number the page leads with, and the line that says what it is a share of."""
    share = html.escape(percent(national.stale_share))
    stamp = _utc(fetched_at)
    operator_word = "operator" if operators == 1 else "operators"
    return f"""
<div style="margin:0.25rem 0 1.25rem 0">
  <div style="font-size:0.95rem;color:{t["ink_2"]}">National stale share</div>
  <div style="font-size:3.5rem;font-weight:600;line-height:1.1;color:{t["ink"]}">
    {share}</div>
  <div style="font-size:0.95rem;color:{t["ink_2"]};margin-top:0.35rem">
    of {national.known:,} charge points with a readable timestamp report a status older
    than 24 hours &middot; {national.charge_points:,} charge points, {operators} {operator_word}
    &middot; snapshot {stamp:%Y-%m-%d %H:%M} UTC</div>
</div>
"""


def registry_note(unpublished: int, unmatched: int) -> str:
    """The caption that says what the publish filter did to this snapshot."""
    excluded = f"{unpublished:,} unpublished {'location' if unpublished == 1 else 'locations'}"
    if unmatched == 1:
        missing = "1 location in the live feed is missing from the registry file and is kept."
    else:
        missing = (
            f"{unmatched:,} locations in the live feed are missing from the registry file "
            "and are kept."
        )
    return f"{excluded} excluded; {missing}"


def scorecard_registry_note(unpublished: int, unmatched: int, static_only: int) -> str:
    """The caption that reports all three location-join counts for the scorecard."""
    excluded = (
        f"{unpublished:,} unpublished {'location' if unpublished == 1 else 'locations'} excluded"
    )
    if unmatched == 1:
        missing = "1 location in the live feed is missing from the static file and is kept"
    else:
        missing = (
            f"{unmatched:,} locations in the live feed are missing from the static file "
            "and are kept"
        )
    if static_only == 1:
        only_static = "1 location appears only in the static file."
    else:
        only_static = f"{static_only:,} locations appear only in the static file."
    return f"{excluded}; {missing}; {only_static}"


def scorecard_national_summary(
    national: OperatorMeasures,
    operators: int,
    fetched_at: datetime,
    t: dict[str, str],
) -> str:
    """National summary strip for the scorecard page, using ink and grid tokens only."""
    heading = html.escape(national.operator)
    counts = html.escape(
        f"{national.charge_points:,} charge points, {operators} "
        f"{'operator' if operators == 1 else 'operators'}"
    )
    stamp = html.escape(f"snapshot {_utc(fetched_at):%Y-%m-%d %H:%M} UTC")
    items = [
        ("Stale share (>24h)", percent(national.stale_share)),
        ("Median age", hours(national.median_age_hours)),
        ("p90 age", hours(national.p90_age_hours)),
        ("Stamps / EVSE", ratio(national.timestamps_per_evse)),
        ("Tariff coverage", percent(national.tariff_coverage)),
        (
            "Duplicate UIDs",
            f"{national.duplicate_uids:,} ({national.conflicting_uids:,} conflicting)",
        ),
        ("DC share (context)", percent(national.dc_share)),
    ]
    cells = "".join(
        f'<div style="border-top:1px solid {t["grid"]};padding:0.5rem 0">'
        f'<div style="font-size:0.8rem;color:{t["ink_2"]}">{html.escape(label)}</div>'
        f'<div style="font-size:1.25rem;font-weight:600;color:{t["ink"]};margin-top:0.15rem">'
        f"{html.escape(value)}</div>"
        "</div>"
        for label, value in items
    )
    return (
        '<div style="margin:0.25rem 0 1rem 0">'
        f'<div style="font-size:1.15rem;font-weight:600;color:{t["ink"]}">{heading}</div>'
        f'<div style="font-size:0.9rem;color:{t["ink_2"]};margin:0.15rem 0 0.75rem 0">'
        f"{counts} &middot; {stamp}</div>"
        '<div style="display:grid;'
        'grid-template-columns:repeat(auto-fit,minmax(135px,1fr));gap:0.5rem 1rem">'
        f"{cells}</div></div>"
    )


def chart_spec(charted: list[OperatorMeasures], national: float, t: dict[str, str]) -> dict:
    """Ranked horizontal bars, one hue, value at the tip, a rule at the national share."""
    rows = [
        {
            "operator": s.operator,
            "share": s.stale_share,
            "label": percent(s.stale_share, 0),
            "stale": s.stale,
            "known": s.known,
            "points": s.charge_points,
        }
        for s in charted
    ]
    y = {"field": "operator", "type": "nominal", "sort": None, "title": None}
    x = {
        "field": "share",
        "type": "quantitative",
        "title": None,
        "scale": {"domain": [0, 1]},
        "axis": {"format": "%", "tickCount": 5, "grid": True},
    }
    tooltip = [
        {"field": "operator", "title": "Operator"},
        {"field": "share", "title": "Stale share", "format": ".1%"},
        {"field": "stale", "title": "Stale", "format": ","},
        {"field": "known", "title": "With a timestamp", "format": ","},
        {"field": "points", "title": "Charge points", "format": ","},
    ]
    national_label = f"National {percent(national, 0)}"
    return {
        "$schema": "https://vega.github.io/schema/vega-lite/v5.json",
        "height": {"step": BAR_STEP_PX},
        "padding": {"top": 22, "right": 40, "bottom": 4, "left": 4},
        "background": None,
        "config": {
            "font": 'system-ui, -apple-system, "Segoe UI", sans-serif',
            "view": {"stroke": None},
            "axis": {
                "labelColor": t["ink_2"],
                "labelFontSize": 12,
                "gridColor": t["grid"],
                "gridWidth": 1,
                "domainColor": t["axis"],
                "tickColor": t["axis"],
            },
            "axisY": {"grid": False, "domain": False, "ticks": False, "labelPadding": 8},
            "axisX": {"domain": False, "ticks": False, "labelPadding": 6},
        },
        "layer": [
            {
                "data": {"values": [{"share": national, "label": national_label}]},
                "layer": [
                    {
                        "mark": {"type": "rule", "color": t["ink"], "strokeWidth": 1},
                        "encoding": {"x": {"field": "share", "type": "quantitative"}},
                    },
                    {
                        "mark": {
                            "type": "text",
                            "y": -10,
                            "align": "center",
                            "color": t["ink"],
                            "fontSize": 12,
                        },
                        "encoding": {
                            "x": {"field": "share", "type": "quantitative"},
                            "text": {"field": "label"},
                        },
                    },
                ],
            },
            {
                "data": {"values": rows},
                "mark": {
                    "type": "bar",
                    "size": 16,
                    "cornerRadiusEnd": 4,
                    "color": t["bar"],
                },
                "encoding": {"y": y, "x": x, "tooltip": tooltip},
            },
            {
                "data": {"values": rows},
                "mark": {
                    "type": "text",
                    "align": "left",
                    "dx": 6,
                    "color": t["ink_2"],
                    "fontSize": 12,
                },
                "encoding": {"y": y, "x": x, "text": {"field": "label"}},
            },
        ],
    }


def table_rows(summaries: Iterable[OperatorMeasures]) -> list[dict]:
    """One row per operator, largest network first, share leading so it stays on screen."""
    ordered = sorted(summaries, key=lambda s: (-s.charge_points, s.operator))
    return [
        {
            "Operator": s.operator,
            "Stale share": None if s.stale_share is None else round(s.stale_share * 100, 1),
            "Charge points": s.charge_points,
            "Stale": s.stale,
            "Unknown": s.unknown,
        }
        for s in ordered
    ]


def scorecard_table_rows(summaries: Iterable[OperatorMeasures]) -> list[dict]:
    """All data-quality measures per operator, largest network first, with DC share as context."""
    ordered = sorted(summaries, key=lambda s: (-s.charge_points, s.operator))
    return [
        {
            "Operator": s.operator,
            "Charge points": s.charge_points,
            "DC share": None if s.dc_share is None else round(s.dc_share * 100, 1),
            "Stale share": None if s.stale_share is None else round(s.stale_share * 100, 1),
            "Median age (h)": None if s.median_age_hours is None else round(s.median_age_hours, 1),
            "p90 age (h)": None if s.p90_age_hours is None else round(s.p90_age_hours, 1),
            "Stamps / EVSE": (
                None if s.timestamps_per_evse is None else round(s.timestamps_per_evse, 2)
            ),
            "Tariff coverage": (
                None if s.tariff_coverage is None else round(s.tariff_coverage * 100, 1)
            ),
            "Duplicate UIDs": s.duplicate_uids,
            "Conflicting UIDs": s.conflicting_uids,
            "Unknown": s.unknown,
            "Unmatched connectors": s.unmatched_connectors,
        }
        for s in ordered
    ]
