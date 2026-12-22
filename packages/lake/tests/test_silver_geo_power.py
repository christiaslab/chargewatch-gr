"""Unit tests for city Latin normalisation, ELSTAT NUTS-2 assignment, and AC/DC power rules."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from chargewatch_lake.geo import (
    UNKNOWN_REGION_CODE,
    UNKNOWN_REGION_NAME,
    assign_elstat_region,
    normalize_city_latin,
)
from chargewatch_lake.power import classify_power, classify_power_band


@pytest.mark.parametrize(
    ("raw_city", "expected"),
    [
        ("Athens", "Athens"),
        ("Αθήνα", "Athens"),
        ("ΑΘΗΝΑ", "Athens"),
        ("Athina", "Athens"),
        ("  αθήνα  ", "Athens"),
        ("Thessaloniki", "Thessaloniki"),
        ("ΘΕΣΣΑΛΟΝΙΚΗ", "Thessaloniki"),
        ("Θεσσαλονίκη", "Thessaloniki"),
        ("Πειραιάς", "Piraeus"),
        ("Piraeus", "Piraeus"),
        ("Ηράκλειο", "Heraklion"),
        ("Irakleio", "Heraklion"),
        ("Πάτρα", "Patras"),
        ("Λάρισα", "Larissa"),
        ("Κέρκυρα", "Corfu"),
        ("Ρόδος", "Rhodes"),
        ("Ιωάννινα", "Ioannina"),
        ("Χανιά", "Chania"),
        ("Μαρούσι", "Marousi"),
        ("Αμαρούσιο", "Marousi"),
        ("Καβάλα", "Kavala"),
        ("   ", None),
        (None, None),
    ],
)
def test_normalize_city_latin_merges_greek_and_latin_variants(raw_city, expected):
    assert normalize_city_latin(raw_city) == expected


@pytest.mark.parametrize(
    ("city_label", "lat", "lon", "expected_code", "expected_name"),
    [
        ("Athens", 37.9838, 23.7275, "EL30", "Attica"),
        ("Piraeus", 37.9430, 23.6462, "EL30", "Attica"),
        ("Mytilene", 39.1070, 26.5550, "EL41", "North Aegean"),
        ("Chios", 38.3680, 26.1360, "EL41", "North Aegean"),
        ("Rhodes", 36.4340, 28.2270, "EL42", "South Aegean"),
        ("Santorini", 36.4160, 25.4320, "EL42", "South Aegean"),
        ("Heraklion", 35.3387, 25.1442, "EL43", "Crete"),
        ("Chania", 35.5138, 24.0180, "EL43", "Crete"),
        ("Alexandroupoli", 40.8460, 25.8740, "EL51", "Eastern Macedonia and Thrace"),
        ("Kavala", 40.9396, 24.4068, "EL51", "Eastern Macedonia and Thrace"),
        ("Thessaloniki", 40.6401, 22.9444, "EL52", "Central Macedonia"),
        ("Serres", 41.0850, 23.5480, "EL52", "Central Macedonia"),
        ("Kozani", 40.3007, 21.7889, "EL53", "Western Macedonia"),
        ("Ioannina", 39.6650, 20.8537, "EL54", "Epirus"),
        ("Larissa", 39.6390, 22.4191, "EL61", "Thessaly"),
        ("Volos", 39.3622, 22.9422, "EL61", "Thessaly"),
        ("Corfu", 39.6243, 19.9217, "EL62", "Ionian Islands"),
        ("Zakynthos", 37.7870, 20.8980, "EL62", "Ionian Islands"),
        ("Patras", 38.2466, 21.7346, "EL63", "Western Greece"),
        ("Agrinio", 38.6214, 21.4078, "EL63", "Western Greece"),
        ("Lamia", 38.8997, 22.4335, "EL64", "Central Greece"),
        ("Chalkida", 38.4636, 23.5950, "EL64", "Central Greece"),
        ("Tripoli", 37.5089, 22.3794, "EL65", "Peloponnese"),
        ("Kalamata", 37.0389, 22.1142, "EL65", "Peloponnese"),
        ("Corinth", 37.9400, 22.9320, "EL65", "Peloponnese"),
        ("Nea Epidavros", 37.6786, 23.1490, "EL65", "Peloponnese"),
    ],
)
def test_assign_elstat_region_covers_all_13_regions(
    city_label, lat, lon, expected_code, expected_name
):
    code, name = assign_elstat_region(lat, lon)
    assert (code, name) == (expected_code, expected_name), city_label


def test_every_listed_town_gets_its_own_region():
    path = Path(__file__).parent / "fixtures" / "greek_towns.csv"
    with path.open(encoding="utf-8", newline="") as source:
        towns = list(csv.DictReader(source))
    assert len(towns) >= 40
    wrong = {
        row["town"]: (row["region"], found)
        for row in towns
        if (found := assign_elstat_region(float(row["latitude"]), float(row["longitude"]))[0])
        != row["region"]
    }
    assert wrong == {}


def test_assign_elstat_region_rejects_missing_or_out_of_greece_coords():
    assert assign_elstat_region(None, 23.7) == (UNKNOWN_REGION_CODE, UNKNOWN_REGION_NAME)
    assert assign_elstat_region(37.9, None) == (UNKNOWN_REGION_CODE, UNKNOWN_REGION_NAME)
    assert assign_elstat_region(52.52, 13.40) == (UNKNOWN_REGION_CODE, UNKNOWN_REGION_NAME)


def test_classify_power_handles_ac_dc_mixed_fallback_and_unknown():
    ac_json = json.dumps([{"id": "1", "power_type": "AC_3_PHASE", "max_electric_power": 22000}])
    assert classify_power(ac_json) == ("AC", 22.0, "7.4-22kW")

    dc_json = json.dumps([{"id": "1", "power_type": "DC", "max_electric_power": 180000}])
    assert classify_power(dc_json) == ("DC", 180.0, ">150kW")

    mixed_json = json.dumps(
        [
            {"id": "1", "power_type": "AC_3_PHASE", "max_electric_power": 22000},
            {"id": "2", "power_type": "DC", "max_electric_power": 60000},
        ]
    )
    assert classify_power(mixed_json) == ("MIXED", 60.0, "50-150kW")

    # Fallback to voltage * amperage when max_electric_power is absent.
    va_json = json.dumps(
        [
            {
                "id": "1",
                "power_type": "AC_1_PHASE",
                "max_electric_power": None,
                "max_voltage": 230,
                "max_amperage": 32,
            }
        ]
    )
    assert classify_power(va_json) == ("AC", 7.36, "<=7.4kW")

    assert classify_power(None) == ("UNKNOWN", None, "UNKNOWN")
    assert classify_power("not-json") == ("UNKNOWN", None, "UNKNOWN")
    assert classify_power_band(50.0) == "22-50kW"


@pytest.mark.parametrize(
    ("volts", "expected"),
    [
        (230, ("AC", 22.08, "7.4-22kW")),  # line to neutral, as OCPI 2.2.1 defines it
        (400, ("AC", 22.17, "7.4-22kW")),  # line to line
        (300, ("AC", None, "UNKNOWN")),
        (690, ("AC", None, "UNKNOWN")),
    ],
)
def test_three_phase_power_follows_the_stated_voltage(volts, expected):
    connector = {"power_type": "AC_3_PHASE", "max_voltage": volts, "max_amperage": 32}
    assert classify_power(json.dumps([connector])) == expected


@pytest.mark.parametrize(
    ("kw", "band"),
    [(7.4, "<=7.4kW"), (7.6, "7.4-22kW"), (22.4, "7.4-22kW"), (22.5, "22-50kW"), (160, ">150kW")],
)
def test_power_band_limits_allow_two_percent(kw, band):
    assert classify_power_band(kw) == band
