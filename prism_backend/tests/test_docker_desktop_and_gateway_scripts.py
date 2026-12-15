"""Regression tests for Docker bot desktop X11 lock cleanup and Hermes dashboard gateway keepalive."""

from __future__ import annotations

from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]
BOT_DESKTOP_SCRIPT = REPO_ROOT / "deploy" / "docker" / "run-hermes-bot-desktop.sh"
DASHBOARD_SCRIPT = REPO_ROOT / "deploy" / "docker" / "run-hermes-dashboard.sh"


def _read_lf(path: Path) -> str:
    raw = path.read_bytes()
    assert b"\r\n" not in raw, f"{path.name} must use pure LF line endings"
    return raw.decode("utf-8")


def test_bot_desktop_cleans_stale_x11_locks():
    text = _read_lf(BOT_DESKTOP_SCRIPT)
    assert text.startswith("#!/usr/bin/env bash\n")
    assert "set -euo pipefail" in text
    assert "/proc/$lock_pid/cmdline" in text
    assert "Xvfb" in text
    assert 'rm -f -- "$lock_file" "$sock_file"' in text


def test_dashboard_disables_idle_exit_and_supervises_gateway():
    text = _read_lf(DASHBOARD_SCRIPT)
    assert text.startswith("#!/bin/bash\n")
    assert "set -euo pipefail" in text
    assert 'gw["unmanaged_idle_exit_seconds"] = 0' in text
    assert "_gateway_alive()" in text
    assert "_ensure_gateway()" in text
    assert "gateway ensure" in text
    assert "trap cleanup TERM INT EXIT" in text
