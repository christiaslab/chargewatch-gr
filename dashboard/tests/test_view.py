"""The presentation helpers: the chart spec, the hero block, the scorecard and the table rows."""

from datetime import UTC, datetime, timedelta, timezone

from feeds import operator_row
from stale import by_stale_share
from view import (
    TOKENS,
    chart_spec,
    hero,
    hours,
    percent,
    ratio,
    registry_note,
    scorecard_national_summary,
    scorecard_registry_note,
    scorecard_table_rows,
    table_rows,
)

OPERATORS = [
    operator_row("BLK", charge_points=40, stale=30),
    operator_row("NRG", charge_points=100, stale=50),
]


def test_percent_formats_and_handles_missing():
    assert percent(0.3612) == "36.1%"
    assert percent(0.3612, 0) == "36%"
    assert percent(None) == "n/a"


def test_hours_and_ratio_format_and_handle_missing():
    assert hours(None) == "n/a"
    assert hours(0.088) == "0.1 h"
    assert hours(50.76) == "50.8 h"
    assert ratio(None) == "n/a"
    assert ratio(1 / 18) == "0.06"
    assert ratio(1.0) == "1.00"


def test_chart_ranks_bars_labels_tips_and_marks_the_national_share():
    spec = chart_spec(OPERATORS, 0.4, TOKENS["light"])
    national, bars, labels = spec["layer"]

    assert bars["mark"]["type"] == "bar"
    assert bars["mark"]["size"] <= 24
    assert bars["mark"]["cornerRadiusEnd"] == 4
    assert bars["encoding"]["y"]["sort"] is None
    assert [row["label"] for row in bars["data"]["values"]] == ["75%", "50%"]
    assert labels["mark"]["type"] == "text"
    assert national["data"]["values"] == [{"share": 0.4, "label": "National 40%"}]


def test_chart_preserves_pre_sorted_tie_break_order():
    tied = by_stale_share(
        [
            operator_row("BBB", charge_points=30, stale=15),
            operator_row("AAA", charge_points=30, stale=15),
            operator_row("BIG", charge_points=80, stale=40),
        ]
    )
    spec = chart_spec(tied, 0.5, TOKENS["light"])
    bars = spec["layer"][1]
    assert bars["encoding"]["y"]["sort"] is None
    assert [row["operator"] for row in bars["data"]["values"]] == ["BIG", "AAA", "BBB"]


def test_chart_text_never_wears_the_bar_colour():
    for mode, tokens in TOKENS.items():
        spec = chart_spec(OPERATORS, 0.4, tokens)
        text_colours = {spec["layer"][2]["mark"]["color"]}
        text_colours |= {layer["mark"]["color"] for layer in spec["layer"][0]["layer"]}
        assert tokens["bar"] not in text_colours, mode


def test_hero_states_the_denominator_and_snapshot_time():
    national = operator_row("All operators", charge_points=150, stale=80, unknown=10)
    html_out = hero(national, 2, datetime(2026, 12, 3, 16, 9, tzinfo=UTC), TOKENS["dark"])

    assert "57.1%" in html_out
    assert "140 charge points with a readable timestamp" in html_out
    assert "2026-12-03 16:09 UTC" in html_out
    assert TOKENS["dark"]["ink"] in html_out


def test_hero_and_scorecard_convert_non_utc_offset_to_utc_and_singularize_operator():
    national = operator_row("All operators", charge_points=10, stale=2)
    athens = datetime(2026, 12, 6, 8, 8, tzinfo=timezone(timedelta(hours=2)))

    hero_html = hero(national, 1, athens, TOKENS["light"])
    assert "1 operator" in hero_html
    assert "1 operators" not in hero_html
    assert "2026-12-06 06:08 UTC" in hero_html

    summary_html = scorecard_national_summary(national, 1, athens, TOKENS["light"])
    assert "1 operator" in summary_html
    assert "1 operators" not in summary_html
    assert "2026-12-06 06:08 UTC" in summary_html


def test_table_rows_keep_unknown_and_missing_share():
    rows = table_rows([operator_row("XYZ", charge_points=5, unknown=5)])
    assert rows == [
        {"Operator": "XYZ", "Stale share": None, "Charge points": 5, "Stale": 0, "Unknown": 5}
    ]


def test_registry_note_states_both_counts_in_plain_words():
    assert registry_note(41, 3) == (
        "41 unpublished locations excluded; 3 locations in the live feed are missing from "
        "the registry file and are kept."
    )
    assert registry_note(1234, 0).startswith("1,234 unpublished locations excluded; 0 ")


def test_registry_note_uses_the_singular_for_one():
    assert registry_note(1, 1) == (
        "1 unpublished location excluded; 1 location in the live feed is missing from "
        "the registry file and is kept."
    )
    assert registry_note(0, 1).startswith("0 unpublished locations excluded; 1 location ")


def test_scorecard_registry_note_reports_all_three_counts():
    assert scorecard_registry_note(41, 1, 2) == (
        "41 unpublished locations excluded; 1 location in the live feed is missing from "
        "the static file and is kept; 2 locations appear only in the static file."
    )
    assert scorecard_registry_note(1, 1, 1) == (
        "1 unpublished location excluded; 1 location in the live feed is missing from "
        "the static file and is kept; 1 location appears only in the static file."
    )
    assert scorecard_registry_note(0, 0, 0) == (
        "0 unpublished locations excluded; 0 locations in the live feed are missing from "
        "the static file and are kept; 0 locations appear only in the static file."
    )
    assert scorecard_registry_note(1234, 2, 1000).endswith(
        "1,000 locations appear only in the static file."
    )


def test_scorecard_national_summary_renders_all_figures_and_never_uses_bar_colour():
    national = operator_row(
        "All operators",
        charge_points=125,
        stale=26,
        unknown=0,
        median_age_hours=0.3269,
        p90_age_hours=473.2358,
        distinct_timestamps=45,
        connectors=130,
        tariffed_connectors=30,
        duplicate_uids=8,
        conflicting_uids=4,
        dc_connectors=24,
        unmatched_connectors=3,
    )
    stamp = datetime(2026, 12, 6, 6, 8, tzinfo=UTC)
    for mode, tokens in TOKENS.items():
        rendered = scorecard_national_summary(national, 5, stamp, tokens)
        assert "All operators" in rendered
        assert "125 charge points, 5 operators" in rendered
        assert "2026-12-06 06:08 UTC" in rendered
        assert "20.8%" in rendered
        assert "0.3 h" in rendered
        assert "473.2 h" in rendered
        assert "0.36" in rendered
        assert "23.1%" in rendered
        assert "8 (4 conflicting)" in rendered
        assert "18.9%" in rendered
        assert tokens["ink"] in rendered
        assert tokens["ink_2"] in rendered
        assert tokens["grid"] in rendered
        assert tokens["bar"] not in rendered, mode


def test_scorecard_national_summary_escapes_html():
    national = operator_row("<script>alert(1)</script>", charge_points=10, stale=2)
    rendered = scorecard_national_summary(
        national, 1, datetime(2026, 12, 6, 6, 8, tzinfo=UTC), TOKENS["light"]
    )
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in rendered
    assert "<script>" not in rendered


def test_table_rows_list_the_largest_networks_first():
    rows = table_rows([operator_row("TOT", 3, 3), *OPERATORS])
    assert [row["Operator"] for row in rows] == ["NRG", "BLK", "TOT"]
    assert list(rows[0]) == ["Operator", "Stale share", "Charge points", "Stale", "Unknown"]


def test_scorecard_table_rows_columns_ordering_and_rounding():
    ppc = operator_row(
        "PPC",
        charge_points=78,
        stale=8,
        median_age_hours=0.088,
        p90_age_hours=142.33,
        distinct_timestamps=16,
        connectors=82,
        tariffed_connectors=4,
        duplicate_uids=8,
        conflicting_uids=4,
        dc_connectors=8,
        unmatched_connectors=0,
    )
    empty = operator_row("XYZ", charge_points=5, unknown=5)
    rows = scorecard_table_rows([empty, ppc])

    assert [row["Operator"] for row in rows] == ["PPC", "XYZ"]
    assert list(rows[0]) == [
        "Operator",
        "Charge points",
        "DC share",
        "Stale share",
        "Median age (h)",
        "p90 age (h)",
        "Stamps / EVSE",
        "Tariff coverage",
        "Duplicate UIDs",
        "Conflicting UIDs",
        "Unknown",
        "Unmatched connectors",
    ]
    assert rows[0] == {
        "Operator": "PPC",
        "Charge points": 78,
        "DC share": 9.8,
        "Stale share": 10.3,
        "Median age (h)": 0.1,
        "p90 age (h)": 142.3,
        "Stamps / EVSE": 0.21,
        "Tariff coverage": 4.9,
        "Duplicate UIDs": 8,
        "Conflicting UIDs": 4,
        "Unknown": 0,
        "Unmatched connectors": 0,
    }
    assert rows[1] == {
        "Operator": "XYZ",
        "Charge points": 5,
        "DC share": None,
        "Stale share": None,
        "Median age (h)": None,
        "p90 age (h)": None,
        "Stamps / EVSE": None,
        "Tariff coverage": None,
        "Duplicate UIDs": 0,
        "Conflicting UIDs": 0,
        "Unknown": 5,
        "Unmatched connectors": 0,
    }
