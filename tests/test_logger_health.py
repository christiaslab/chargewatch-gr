"""Offline unit tests and read-only safety guards for tools/logger_health.py."""

import ast
import importlib.util
import json
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
LOGGER_HEALTH_PATH = REPO_ROOT / "tools" / "logger_health.py"
_spec = importlib.util.spec_from_file_location("logger_health", LOGGER_HEALTH_PATH)
assert _spec is not None and _spec.loader is not None
logger_health = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(logger_health)

ALLOWED_GCLOUD_PREFIXES = (
    ("scheduler", "jobs", "list"),
    ("run", "services", "describe"),
    ("storage", "ls"),
)


def _dyn(size, day, hhmm):
    compact = day.replace("-", "")
    obj = f"gs://b/raw/dynamic/dt={day}/{compact}T{hhmm}Z.json.zip"
    return f"{size:>8}  {day}T{hhmm[:2]}:{hhmm[2:]}:05Z  {obj}"


def _sta(size, day, hhmm="0300"):
    compact = day.replace("-", "")
    obj = f"gs://b/raw/static/dt={day}/{compact}T{hhmm}Z.json.zip"
    return f"{size:>8}  {day}T03:05:01Z  {obj}"


def test_parse_scheduler_jobs():
    raw = json.dumps(
        [
            {
                "name": "projects/p/locations/europe-west1/jobs/chargewatch-logger-dynamic",
                "state": "ENABLED",
            },
            {
                "name": "projects/p/locations/europe-west1/jobs/chargewatch-logger-static",
                "state": "PAUSED",
            },
        ]
    )
    assert logger_health.parse_scheduler_jobs(raw) == {
        "chargewatch-logger-dynamic": "ENABLED",
        "chargewatch-logger-static": "PAUSED",
    }
    assert logger_health.parse_scheduler_jobs("") == {}


def test_parse_run_service():
    ready_payload = json.dumps(
        {
            "status": {
                "latestReadyRevisionName": "chargewatch-logger-00005-llh",
                "conditions": [
                    {"type": "ConfigurationsReady", "status": "True"},
                    {"type": "Ready", "status": "True"},
                ],
            }
        }
    )
    assert logger_health.parse_run_service(ready_payload) == ("chargewatch-logger-00005-llh", True)

    unready_payload = json.dumps(
        {
            "status": {
                "latestCreatedRevisionName": "chargewatch-logger-00006-abc",
                "conditions": [{"type": "Ready", "status": "False"}],
            }
        }
    )
    assert logger_health.parse_run_service(unready_payload) == (
        "chargewatch-logger-00006-abc",
        False,
    )


@pytest.mark.parametrize(
    ("now_utc", "expected"),
    [
        (
            datetime(2026, 12, 13, 0, 5, tzinfo=UTC),
            (
                datetime(2026, 12, 6, 0, 0, tzinfo=UTC),
                datetime(2026, 12, 12, 23, 50, tzinfo=UTC),
                date(2026, 12, 6),
                date(2026, 12, 12),
            ),
        ),
        (
            datetime(2026, 12, 13, 1, 0, tzinfo=UTC),
            (
                datetime(2026, 12, 6, 1, 0, tzinfo=UTC),
                datetime(2026, 12, 13, 0, 50, tzinfo=UTC),
                date(2026, 12, 6),
                date(2026, 12, 12),
            ),
        ),
        (
            datetime(2026, 12, 13, 3, 59, tzinfo=UTC),
            (
                datetime(2026, 12, 6, 3, 50, tzinfo=UTC),
                datetime(2026, 12, 13, 3, 40, tzinfo=UTC),
                date(2026, 12, 6),
                date(2026, 12, 12),
            ),
        ),
        (
            datetime(2026, 12, 13, 4, 0, tzinfo=UTC),
            (
                datetime(2026, 12, 6, 4, 0, tzinfo=UTC),
                datetime(2026, 12, 13, 3, 50, tzinfo=UTC),
                date(2026, 12, 7),
                date(2026, 12, 13),
            ),
        ),
    ],
)
def test_compute_window_boundaries(now_utc, expected):
    assert logger_health.compute_window(now_utc, 7) == expected


def test_analyze_dynamic_listing_clean_and_ignores_foreign_lines():
    smoke_uri = "gs://b/raw/smoke/GR.IDRO.dynamic.data.latest.json.zip"
    listing = "\n".join(
        [
            _dyn(850000, "2026-12-13", "0000"),
            _dyn(852000, "2026-12-13", "0010"),
            _dyn(848000, "2026-12-13", "0020"),
            _dyn(851000, "2026-12-13", "0030"),
            f"   12345  2026-09-20T08:03:00Z  {smoke_uri}",
            _sta(999999, "2026-12-13"),
            "TOTAL: 6 objects, 4413344 bytes (4.21 MiB)",
        ]
    )
    result = logger_health.analyze_dynamic_listing(
        listing,
        datetime(2026, 12, 13, 0, 0, tzinfo=UTC),
        datetime(2026, 12, 13, 0, 30, tzinfo=UTC),
    )
    assert result["expected"] == 4
    assert result["found"] == 4
    assert result["missing_count"] == 0
    assert result["missing_slots"] == []
    assert result["size_min"] == 848000
    assert result["size_median"] == 850500.0
    assert result["size_max"] == 852000
    assert result["outlier_count"] == 0
    assert result["outliers"] == []


def test_analyze_dynamic_listing_detects_missing_and_outliers():
    listing = "\n".join(
        [
            _dyn(100000, "2026-12-13", "0000"),
            _dyn(100000, "2026-12-13", "0010"),
            _dyn(40000, "2026-12-13", "0020"),
            _dyn(160000, "2026-12-13", "0040"),
            _dyn(100000, "2026-12-13", "0050"),
        ]
    )
    result = logger_health.analyze_dynamic_listing(
        listing,
        datetime(2026, 12, 13, 0, 0, tzinfo=UTC),
        datetime(2026, 12, 13, 0, 50, tzinfo=UTC),
    )
    assert result["expected"] == 6
    assert result["found"] == 5
    assert result["missing_count"] == 1
    assert result["missing_slots"] == ["2026-12-13T00:30Z"]
    assert result["size_median"] == 100000.0
    assert result["outlier_count"] == 2
    assert result["outliers"] == [
        {"slot": "2026-12-13T00:20Z", "size": 40000},
        {"slot": "2026-12-13T00:40Z", "size": 160000},
    ]


def test_analyze_static_listing_clean_missing_and_outliers():
    listing = "\n".join(
        [
            _sta(500000, "2026-12-11"),
            _sta(510000, "2026-12-13"),
            _dyn(100000, "2026-12-12", "0300"),
            "TOTAL: 3 objects, 1110000 bytes",
        ]
    )
    clean = logger_health.analyze_static_listing(listing, date(2026, 12, 11), date(2026, 12, 11))
    assert clean["expected"] == 1
    assert clean["found"] == 1
    assert clean["missing_count"] == 0
    assert clean["outlier_count"] == 0
    assert clean["size_min"] == 500000

    with_gap = logger_health.analyze_static_listing(listing, date(2026, 12, 11), date(2026, 12, 13))
    assert with_gap["expected"] == 3
    assert with_gap["found"] == 2
    assert with_gap["missing_count"] == 1
    assert with_gap["missing_days"] == ["2026-12-12"]
    assert with_gap["size_median"] == 505000.0
    assert with_gap["outlier_count"] == 0

    outlier_listing = "\n".join(
        [
            _sta(100000, "2026-12-09"),
            _sta(100000, "2026-12-10"),
            _sta(40000, "2026-12-11"),
            _sta(160000, "2026-12-12"),
            _sta(100000, "2026-12-13"),
        ]
    )
    with_outliers = logger_health.analyze_static_listing(
        outlier_listing, date(2026, 12, 9), date(2026, 12, 13)
    )
    assert with_outliers["outlier_count"] == 2
    assert with_outliers["outliers"] == [
        {"day": "2026-12-11", "size": 40000},
        {"day": "2026-12-12", "size": 160000},
    ]


def test_analyze_empty_listings():
    dyn_empty = logger_health.analyze_dynamic_listing(
        "",
        datetime(2026, 12, 13, 0, 0, tzinfo=UTC),
        datetime(2026, 12, 13, 0, 20, tzinfo=UTC),
    )
    assert dyn_empty["expected"] == 3
    assert dyn_empty["found"] == 0
    assert dyn_empty["missing_count"] == 3
    assert dyn_empty["size_min"] is None
    assert dyn_empty["size_median"] is None
    assert dyn_empty["size_max"] is None
    assert dyn_empty["outlier_count"] == 0

    sta_empty = logger_health.analyze_static_listing("", date(2026, 12, 11), date(2026, 12, 13))
    assert sta_empty["expected"] == 3
    assert sta_empty["found"] == 0
    assert sta_empty["missing_count"] == 3
    assert sta_empty["size_min"] is None
    assert sta_empty["size_median"] is None
    assert sta_empty["size_max"] is None
    assert sta_empty["outlier_count"] == 0


def test_evaluate_health_pass_and_fail_conditions():
    healthy_scheduler = {
        "chargewatch-logger-dynamic": "ENABLED",
        "chargewatch-logger-static": "ENABLED",
    }
    healthy_dynamic = {"missing_count": 0, "outlier_count": 0}
    healthy_static = {"missing_count": 0, "outlier_count": 0}

    ok = logger_health.evaluate_health(
        healthy_scheduler, "rev-1", True, healthy_dynamic, healthy_static
    )
    assert ok["result"] == "PASS"
    assert ok["issues"] == []

    paused = logger_health.evaluate_health(
        {"chargewatch-logger-dynamic": "PAUSED", "chargewatch-logger-static": "ENABLED"},
        "rev-1",
        True,
        healthy_dynamic,
        healthy_static,
    )
    assert paused["result"] == "FAIL"
    assert any("chargewatch-logger-dynamic" in issue for issue in paused["issues"])

    unready = logger_health.evaluate_health(
        healthy_scheduler, "rev-1", False, healthy_dynamic, healthy_static
    )
    assert unready["result"] == "FAIL"
    assert any("not ready" in issue for issue in unready["issues"])

    no_rev = logger_health.evaluate_health(
        healthy_scheduler, "", True, healthy_dynamic, healthy_static
    )
    assert no_rev["result"] == "FAIL"
    assert any("revision" in issue for issue in no_rev["issues"])

    missing_dyn = logger_health.evaluate_health(
        healthy_scheduler, "rev-1", True, {"missing_count": 2, "outlier_count": 0}, healthy_static
    )
    assert missing_dyn["result"] == "FAIL"
    assert any("missing 2 slots" in issue for issue in missing_dyn["issues"])

    outlier_dyn = logger_health.evaluate_health(
        healthy_scheduler, "rev-1", True, {"missing_count": 0, "outlier_count": 1}, healthy_static
    )
    assert outlier_dyn["result"] == "FAIL"
    assert any("dynamic archive has 1 size outliers" in issue for issue in outlier_dyn["issues"])

    missing_static = logger_health.evaluate_health(
        healthy_scheduler, "rev-1", True, healthy_dynamic, {"missing_count": 1, "outlier_count": 0}
    )
    assert missing_static["result"] == "FAIL"
    assert any("missing 1 days" in issue for issue in missing_static["issues"])

    outlier_static = logger_health.evaluate_health(
        healthy_scheduler, "rev-1", True, healthy_dynamic, {"missing_count": 0, "outlier_count": 1}
    )
    assert outlier_static["result"] == "FAIL"
    assert any("static archive has 1 size outliers" in issue for issue in outlier_static["issues"])

    dup_static = logger_health.evaluate_health(
        healthy_scheduler,
        "rev-1",
        True,
        healthy_dynamic,
        {"missing_count": 0, "outlier_count": 0, "duplicate_day_count": 1},
    )
    assert dup_static["result"] == "FAIL"
    assert any("duplicate days" in issue for issue in dup_static["issues"])


def test_zero_byte_objects_and_duplicate_static_days_are_flagged():
    zero_dyn = "\n".join(
        [
            _dyn(0, "2026-12-13", "0000"),
            _dyn(0, "2026-12-13", "0010"),
        ]
    )
    dyn_res = logger_health.analyze_dynamic_listing(
        zero_dyn,
        datetime(2026, 12, 13, 0, 0, tzinfo=UTC),
        datetime(2026, 12, 13, 0, 10, tzinfo=UTC),
    )
    assert dyn_res["outlier_count"] == 2

    dup_sta = "\n".join(
        [
            _sta(500000, "2026-12-13", "0300"),
            _sta(500000, "2026-12-13", "0310"),
        ]
    )
    sta_res = logger_health.analyze_static_listing(dup_sta, date(2026, 12, 13), date(2026, 12, 13))
    assert sta_res["duplicate_day_count"] == 1
    assert sta_res["duplicate_days"] == ["2026-12-13"]


@pytest.mark.parametrize(
    "argv",
    [
        ["--service=--flags-file=/etc/passwd"],
        ["--bucket=../escape"],
        ["--bucket=-bad"],
        ["--bucket=UPPER"],
        ["--project=bad proj"],
        ["--project=a..b"],
        ["--region=/bad"],
        ["--prefix="],
        ["--prefix=/raw"],
        ["--prefix=raw/"],
        ["--prefix=raw//nested"],
        ["--prefix=raw/../other"],
        ["--prefix=-raw"],
        ["--days=0"],
    ],
)
def test_cli_rejects_invalid_flags(argv, capsys):
    assert logger_health.main(argv) == 2
    assert "usage:" in capsys.readouterr().err


def test_logger_health_gcloud_invocations_match_read_only_allowlist():
    source = LOGGER_HEALTH_PATH.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(LOGGER_HEALTH_PATH))

    subprocess_calls: list[ast.Call] = []
    gcloud_calls: list[tuple[str, ...]] = []

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Attribute) and func.attr == "run":
            subprocess_calls.append(node)
        if isinstance(func, ast.Name) and func.id == "_run_gcloud":
            assert node.args, "_run_gcloud must be called with a list literal"
            first_arg = node.args[0]
            assert isinstance(first_arg, ast.List), "_run_gcloud first argument must be a list"
            leading_strings: list[str] = []
            for elt in first_arg.elts:
                if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                    leading_strings.append(elt.value)
                else:
                    break
            gcloud_calls.append(tuple(leading_strings))

    assert len(subprocess_calls) == 1
    cmd_arg = subprocess_calls[0].args[0]
    assert isinstance(cmd_arg, ast.List)
    assert isinstance(cmd_arg.elts[0], ast.Constant) and cmd_arg.elts[0].value == "gcloud"
    assert isinstance(cmd_arg.elts[1], ast.Constant) and cmd_arg.elts[1].value == "--quiet"

    assert len(gcloud_calls) >= 3
    for tokens in gcloud_calls:
        allowed = any(tokens[: len(prefix)] == prefix for prefix in ALLOWED_GCLOUD_PREFIXES)
        assert allowed, f"Disallowed gcloud invocation prefix: {tokens}"
