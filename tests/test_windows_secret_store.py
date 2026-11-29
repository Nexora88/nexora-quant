from __future__ import annotations

import json
import os
import subprocess
from types import SimpleNamespace
from unittest.mock import patch

from app import windows_secret_store


def test_non_windows_returns_no_credentials():
    with patch.object(windows_secret_store.os, "name", "posix"):
        assert windows_secret_store.load_windows_binance_credentials() == {}


def test_missing_dpapi_files_returns_no_credentials(tmp_path):
    with patch.object(windows_secret_store.os, "name", "nt"), patch.object(
        windows_secret_store, "_credential_paths",
        return_value=(tmp_path / "missing.json", tmp_path / "key.dpapi", tmp_path / "secret.dpapi"),
    ):
        assert windows_secret_store.load_windows_binance_credentials() == {}


def test_runner_installer_json_envelope_is_decrypted_for_current_user(tmp_path):
    envelope = tmp_path / "mainnet-credentials.dpapi.json"
    envelope.write_text(json.dumps({
        "version": 1,
        "user": "MACHINE\\runner",
        "api_key_dpapi": "protected-key",
        "api_secret_dpapi": "protected-secret",
    }), encoding="utf-8")
    expected = {"BINANCE_API_KEY": "runtime-key", "BINANCE_API_SECRET": "runtime-secret"}
    fake = SimpleNamespace(returncode=0, stdout=json.dumps(expected), stderr="")
    with patch.object(windows_secret_store.os, "name", "nt"), patch.object(
        windows_secret_store, "_credential_paths",
        return_value=(envelope, tmp_path / "unused-key", tmp_path / "unused-secret"),
    ), patch.object(windows_secret_store.subprocess, "run", return_value=fake) as run:
        assert windows_secret_store.load_windows_binance_credentials() == expected
    assert run.call_args.kwargs["env"]["NEXORA_DPAPI_ENVELOPE_FILE"] == str(envelope)


def test_runtime_env_is_not_overwritten():
    with patch.object(
        windows_secret_store, "load_windows_binance_credentials",
        return_value={"BINANCE_API_KEY": "stored-key", "BINANCE_API_SECRET": "stored-secret"},
    ), patch.dict(os.environ, {"BINANCE_API_KEY": "explicit-key"}, clear=False):
        windows_secret_store.apply_windows_binance_credentials()
        assert os.environ["BINANCE_API_KEY"] == "explicit-key"
        assert os.environ["BINANCE_API_SECRET"] == "stored-secret"
