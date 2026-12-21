from __future__ import annotations

import ast
import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from sherlog.tools.backend import TelemetryBackend
from sherlog_env.recorder.replayer import SnapshotTelemetryBackend

REPO_ROOT = Path(__file__).resolve().parents[2]
DEV_SNAPSHOTS = sorted((REPO_ROOT / "data" / "snapshots").glob("*_dev.json"))


@pytest.fixture(scope="module")
def sample_snapshot_path() -> Path:
    assert DEV_SNAPSHOTS, "No *_dev.json snapshots found in data/snapshots/"
    return DEV_SNAPSHOTS[0]


@pytest.fixture(scope="module")
def replayer(sample_snapshot_path: Path) -> SnapshotTelemetryBackend:
    return SnapshotTelemetryBackend(sample_snapshot_path)


def test_protocol_conformance(replayer: SnapshotTelemetryBackend) -> None:
    assert isinstance(replayer, TelemetryBackend)


def test_determinism(replayer: SnapshotTelemetryBackend) -> None:
    metrics = replayer.list_metrics()
    assert metrics
    m = metrics[0]

    assert replayer.get_alerts() == replayer.get_alerts()
    assert replayer.query_metrics(m, window_minutes=30) == replayer.query_metrics(
        m, window_minutes=30
    )
    assert replayer.search_logs(window_minutes=30, limit=50) == replayer.search_logs(
        window_minutes=30, limit=50
    )
    assert replayer.get_traces(limit=10) == replayer.get_traces(limit=10)
    assert replayer.get_deploys(window_minutes=60) == replayer.get_deploys(window_minutes=60)


def test_no_label_leakage(sample_snapshot_path: Path, replayer: SnapshotTelemetryBackend) -> None:
    raw_meta = json.loads(sample_snapshot_path.read_text(encoding="utf-8"))
    scenario_id = raw_meta["scenario_id"]

    payload = {
        "alerts": replayer.get_alerts(),
        "metrics": [replayer.query_metrics(m) for m in replayer.list_metrics()],
        "logs": replayer.search_logs(window_minutes=30, limit=200),
        "traces": replayer.get_traces(limit=20),
        "deploys": replayer.get_deploys(window_minutes=60),
    }
    serialized = json.dumps(payload)

    for forbidden in [scenario_id, "_dev", "held-out", "fault_type", "root_cause", "hard_negative"]:
        assert forbidden not in serialized, f"Leaked token {forbidden!r} in replayer output"


def test_time_window_semantics(
    sample_snapshot_path: Path, replayer: SnapshotTelemetryBackend
) -> None:
    ref_time = datetime.fromisoformat(
        json.loads(sample_snapshot_path.read_text(encoding="utf-8"))["timestamp"]
    )
    narrow_cutoff = (ref_time - timedelta(minutes=5)).timestamp()

    m = replayer.list_metrics()[0]
    narrow_series = replayer.query_metrics(m, window_minutes=5)
    wide_series = replayer.query_metrics(m, window_minutes=30)

    narrow_pts = sum(len(s["values"]) for s in narrow_series)
    wide_pts = sum(len(s["values"]) for s in wide_series)
    assert narrow_pts <= wide_pts
    for s in narrow_series:
        for ts, _ in s["values"]:
            assert ts >= narrow_cutoff

    narrow_deploys = replayer.get_deploys(window_minutes=5)
    wide_deploys = replayer.get_deploys(window_minutes=60)
    assert len(narrow_deploys) <= len(wide_deploys)


def test_agent_dependency_boundary() -> None:
    agent_src = REPO_ROOT / "agent" / "src" / "sherlog"
    for py_file in agent_src.rglob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith(("sherlog_env", "sherlog_evals", "sherlog_api"))
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith(("sherlog_env", "sherlog_evals", "sherlog_api"))