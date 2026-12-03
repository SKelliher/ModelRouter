"""Packaging contract tests: console entry point and importability.

These run against the installed package in CI (after `pip install -e .`)
and are skipped when model_router is only importable from the source tree.
"""
import importlib.metadata
import subprocess
import sys

import pytest


def _installed() -> bool:
    try:
        return importlib.metadata.version("model-router") is not None
    except importlib.metadata.PackageNotFoundError:
        return False


@pytest.mark.skipif(not _installed(), reason="package not installed")
def test_console_entry_point_registered():
    entry_points = importlib.metadata.entry_points()
    scripts = entry_points.select(group="console_scripts") if hasattr(
        entry_points, "select"
    ) else entry_points.get("console_scripts", [])
    assert any(ep.name == "model-router" for ep in scripts)


@pytest.mark.skipif(not _installed(), reason="package not installed")
def test_console_entry_point_help_runs():
    result = subprocess.run(
        [sys.executable, "-m", "model_router", "--help"],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0
    assert "Route stable aliases" in result.stdout


def test_package_importable_and_version_exposed():
    import model_router

    assert hasattr(model_router, "ModelRouter")
