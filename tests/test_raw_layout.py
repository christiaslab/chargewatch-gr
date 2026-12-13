import random
from datetime import UTC, date, datetime, timedelta, timezone

import pytest

from chargewatch import raw as raw_pkg
from chargewatch.logger import slot as logger_slot
from chargewatch.raw.layout import (
    DEFAULT_PREFIX,
    FEEDS,
    SLOT_MINUTES,
    MalformedObjectNameError,
    RawObject,
    iter_raw_objects,
    listing_prefix,
    object_name,
)


def test_raw_package_exports_layout_surface():
    for symbol in raw_pkg.__all__:
        assert hasattr(raw_pkg, symbol)
    assert raw_pkg.RawObject is RawObject
    assert raw_pkg.object_name is object_name
    assert raw_pkg.listing_prefix is listing_prefix
    assert raw_pkg.iter_raw_objects is iter_raw_objects
    assert raw_pkg.MalformedObjectNameError is MalformedObjectNameError
    assert raw_pkg.FEEDS == ("dynamic", "static")
    assert raw_pkg.DEFAULT_PREFIX == "raw"
    assert raw_pkg.SLOT_MINUTES == 10


def test_seeded_round_trip_and_boundary_cases():
    rng = random.Random(20261213)
    prefixes = ("raw", "smoke", "dev/raw", "eu/west/raw")
    base = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
    total_slots = 4 * 365 * 24 * (60 // SLOT_MINUTES)

    explicit = [
        RawObject("dynamic", datetime(2025, 12, 31, 23, 50, tzinfo=UTC), prefix="raw"),
        RawObject("static", datetime(2026, 1, 1, 0, 0, tzinfo=UTC), prefix="raw"),
        RawObject("dynamic", datetime(2028, 2, 29, 0, 0, tzinfo=UTC), prefix="dev/raw"),
        RawObject("static", datetime(2028, 2, 29, 23, 50, tzinfo=UTC), prefix="dev/raw"),
        RawObject("dynamic", datetime(2028, 3, 1, 0, 0, tzinfo=UTC), prefix="smoke"),
    ]
    generated = [
        RawObject(
            feed=rng.choice(FEEDS),
            slot=base + timedelta(minutes=SLOT_MINUTES * rng.randrange(total_slots)),
            prefix=rng.choice(prefixes),
        )
        for _ in range(250)
    ]

    for obj in explicit + generated:
        expected_name = object_name(obj.feed, obj.slot, prefix=obj.prefix)
        assert obj.name == expected_name
        assert RawObject.from_name(obj.name, prefix=obj.prefix) == obj


def test_exact_parity_with_logger_slot_object_name():
    assert logger_slot.SLOT_MINUTES == SLOT_MINUTES
    assert logger_slot.object_name is object_name
    for feed in FEEDS:
        for prefix in (DEFAULT_PREFIX, "smoke", "dev/raw"):
            slot = datetime(2026, 9, 22, 10, 40, tzinfo=UTC)
            assert logger_slot.object_name(feed, slot, prefix=prefix) == object_name(
                feed, slot, prefix=prefix
            )


def test_raw_object_normalizes_aware_datetime_to_utc():
    athens = timezone(timedelta(hours=3))
    obj = RawObject(feed="dynamic", slot=datetime(2026, 9, 23, 1, 10, tzinfo=athens))
    assert obj.slot == datetime(2026, 9, 22, 22, 10, tzinfo=UTC)
    assert obj.slot.tzinfo is UTC
    assert obj.name == "raw/dynamic/dt=2026-09-22/20260922T2210Z.json.zip"


def test_raw_object_rejects_naive_datetime():
    with pytest.raises(ValueError, match="timezone-aware"):
        RawObject(feed="dynamic", slot=datetime(2026, 9, 22, 10, 40))


@pytest.mark.parametrize(
    "bad_slot",
    [
        datetime(2026, 9, 22, 10, 45, tzinfo=UTC),
        datetime(2026, 9, 22, 10, 1, tzinfo=UTC),
        datetime(2026, 9, 22, 10, 40, 1, tzinfo=UTC),
        datetime(2026, 9, 22, 10, 40, 0, 1, tzinfo=UTC),
        datetime(2026, 9, 22, 12, 40, tzinfo=timezone(timedelta(hours=5, minutes=45))),
    ],
)
def test_raw_object_rejects_off_grid_slot(bad_slot):
    with pytest.raises(ValueError, match="10-minute"):
        RawObject(feed="dynamic", slot=bad_slot)


@pytest.mark.parametrize("bad_feed", ["smoke", "other", "", "DYNAMIC"])
def test_raw_object_rejects_unknown_feed(bad_feed):
    with pytest.raises(ValueError, match="unknown feed"):
        RawObject(feed=bad_feed, slot=datetime(2026, 9, 22, 10, 40, tzinfo=UTC))


@pytest.mark.parametrize(
    "bad_prefix",
    [
        "",
        "raw/",
        "/raw",
        "a//b",
        "raw ",
        " raw",
        "dev/ raw",
        ".",
        "..",
        "./raw",
        "raw/../other",
        "raw\x00",
    ],
)
def test_raw_object_rejects_invalid_prefix(bad_prefix):
    with pytest.raises(ValueError, match="invalid prefix"):
        RawObject(feed="dynamic", slot=datetime(2026, 9, 22, 10, 40, tzinfo=UTC), prefix=bad_prefix)


def test_listing_prefix_combinations():
    assert listing_prefix() == "raw/"
    assert listing_prefix(prefix="dev/raw") == "dev/raw/"
    assert listing_prefix("dynamic") == "raw/dynamic/"
    assert listing_prefix("static") == "raw/static/"
    assert listing_prefix("dynamic", day=date(2026, 9, 22)) == "raw/dynamic/dt=2026-09-22/"
    assert (
        listing_prefix("static", day=date(2028, 2, 29), prefix="dev/raw")
        == "dev/raw/static/dt=2028-02-29/"
    )


def test_listing_prefix_rejects_invalid_arguments():
    with pytest.raises(ValueError, match="day requires a feed"):
        listing_prefix(day=date(2026, 9, 22))
    with pytest.raises(ValueError, match="unknown feed"):
        listing_prefix("smoke")
    with pytest.raises(ValueError, match="invalid prefix"):
        listing_prefix("dynamic", prefix="raw/")


def test_iter_raw_objects_skips_foreign_names_and_filters_feed():
    names = [
        "raw/smoke/GR.IDRO.dynamic.data.latest.json.zip",
        "smoke/GR.IDRO.dynamic.data.latest.json.zip",
        "other/dynamic/dt=2026-09-22/20260922T1040Z.json.zip",
        "raw/dynamic",
        "raw/dynamic/dt=2026-09-22/20260922T1040Z.json.zip",
        "raw/static/dt=2026-09-22/20260922T0300Z.json.zip",
    ]
    all_objs = list(iter_raw_objects(names))
    assert all_objs == [
        RawObject("dynamic", datetime(2026, 9, 22, 10, 40, tzinfo=UTC)),
        RawObject("static", datetime(2026, 9, 22, 3, 0, tzinfo=UTC)),
    ]

    dynamic_only = list(iter_raw_objects([*names, "raw/static/README.txt"], feed="dynamic"))
    assert dynamic_only == [RawObject("dynamic", datetime(2026, 9, 22, 10, 40, tzinfo=UTC))]


def test_iter_raw_objects_supports_multi_segment_prefix():
    names = [
        "raw/dynamic/dt=2026-09-22/20260922T1040Z.json.zip",
        "dev/raw/smoke/GR.IDRO.dynamic.data.latest.json.zip",
        "dev/raw/dynamic/dt=2026-09-22/20260922T1040Z.json.zip",
        "dev/raw/static/dt=2026-09-22/20260922T0300Z.json.zip",
    ]
    assert list(iter_raw_objects(names, prefix="dev/raw")) == [
        RawObject("dynamic", datetime(2026, 9, 22, 10, 40, tzinfo=UTC), prefix="dev/raw"),
        RawObject("static", datetime(2026, 9, 22, 3, 0, tzinfo=UTC), prefix="dev/raw"),
    ]
    assert list(iter_raw_objects(names, prefix="dev/raw", feed="static")) == [
        RawObject("static", datetime(2026, 9, 22, 3, 0, tzinfo=UTC), prefix="dev/raw"),
    ]


@pytest.mark.parametrize(
    "bad_name",
    [
        "raw/dynamic/dt=2026-09-22/20260923T0000Z.json.zip",
        "raw/dynamic/dt=2026-02-30/20260230T1000Z.json.zip",
        "raw/dynamic/dt=2026-02-29/20260229T1000Z.json.zip",
        "raw/dynamic/dt=2026-09-22/20260922T1045Z.json.zip",
        "raw/dynamic/dt=2026-09-22/20260922T2500Z.json.zip",
        "raw/dynamic/dt=2026-09-22/20260922T1040Z.json",
        "raw/dynamic/dt=2026-09-22/extra/20260922T1040Z.json.zip",
        "raw/dynamic/README.txt",
        "raw/dynamic/dt=2026-09-22/",
        "raw/dynamic/dt=20260922/20260922T1040Z.json.zip",
        "raw/dynamic/2026-09-22/20260922T1040Z.json.zip",
        "raw/dynamic/dt=2026-09-22/20260922T1040Z.json.zip\n",
        "raw/dynamic/dt=٢٠٢٦-٠٩-٢٢/٢٠٢٦٠٩٢٢T١٠٤٠Z.json.zip",
    ],
)
def test_iter_raw_objects_raises_on_malformed_feed_names(bad_name):
    with pytest.raises(MalformedObjectNameError):
        list(iter_raw_objects([bad_name]))


def test_from_name_rejects_wrong_prefix_and_unknown_feed():
    with pytest.raises(MalformedObjectNameError):
        RawObject.from_name("smoke/dynamic/dt=2026-09-22/20260922T1040Z.json.zip")
    with pytest.raises(MalformedObjectNameError):
        RawObject.from_name("raw/other/dt=2026-09-22/20260922T1040Z.json.zip")
    with pytest.raises(MalformedObjectNameError):
        RawObject.from_name("raw/dynamic/dt=٢٠٢٦-٠٩-٢٢/٢٠٢٦٠٩٢٢T١٠٤٠Z.json.zip")
    with pytest.raises(ValueError, match="invalid prefix"):
        RawObject.from_name("raw/dynamic/dt=2026-09-22/20260922T1040Z.json.zip", prefix="raw/")


def test_iter_raw_objects_validates_prefix_and_feed_eagerly():
    with pytest.raises(ValueError, match="invalid prefix"):
        iter_raw_objects([], prefix="raw/")
    with pytest.raises(ValueError, match="unknown feed"):
        iter_raw_objects([], feed="smoke")
