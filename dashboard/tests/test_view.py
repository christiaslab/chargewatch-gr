"""The presentation helpers: the chart spec, the hero block and the table rows."""

from datetime import UTC, datetime

from stale import StaleSummary
from view import TOKENS, chart_spec, hero, percent, registry_note, table_rows

OPERATORS = [
    StaleSummary("BLK", charge_points=40, stale=30, unknown=0),
    StaleSummary("NRG", charge_points=100, stale=50, unknown=0),
]


def test_percent_formats_and_handles_missing():
    assert percent(0.3612) == "36.1%"
    assert percent(0.3612, 0) == "36%"
    assert percent(None) == "n/a"


def test_chart_ranks_bars_labels_tips_and_marks_the_national_share():
    spec = chart_spec(OPERATORS, 0.4, TOKENS["light"])
    national, bars, labels = spec["layer"]

    assert bars["mark"]["type"] == "bar"
    assert bars["mark"]["size"] <= 24
    assert bars["mark"]["cornerRadiusEnd"] == 4
    assert bars["encoding"]["y"]["sort"] == "-x"
    assert [row["label"] for row in bars["data"]["values"]] == ["75%", "50%"]
    assert labels["mark"]["type"] == "text"
    assert national["data"]["values"] == [{"share": 0.4, "label": "National 40%"}]


def test_chart_text_never_wears_the_bar_colour():
    for mode, tokens in TOKENS.items():
        spec = chart_spec(OPERATORS, 0.4, tokens)
        text_colours = {spec["layer"][2]["mark"]["color"]}
        text_colours |= {layer["mark"]["color"] for layer in spec["layer"][0]["layer"]}
        assert tokens["bar"] not in text_colours, mode


def test_hero_states_the_denominator_and_snapshot_time():
    national = StaleSummary("All operators", charge_points=150, stale=80, unknown=10)
    html = hero(national, 2, datetime(2026, 12, 3, 16, 9, tzinfo=UTC), TOKENS["dark"])

    assert "57.1%" in html
    assert "140 charge points with a readable timestamp" in html
    assert "2026-12-03 16:09 UTC" in html
    assert TOKENS["dark"]["ink"] in html


def test_table_rows_keep_unknown_and_missing_share():
    rows = table_rows([StaleSummary("XYZ", charge_points=5, stale=0, unknown=5)])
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


def test_table_rows_list_the_largest_networks_first():
    rows = table_rows([StaleSummary("TOT", 3, 3, 0), *OPERATORS])
    assert [row["Operator"] for row in rows] == ["NRG", "BLK", "TOT"]
    assert list(rows[0]) == ["Operator", "Stale share", "Charge points", "Stale", "Unknown"]
