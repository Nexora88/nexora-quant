from __future__ import annotations
import os
from unittest.mock import patch
from app import windows_secret_store

def test_non_windows_returns_no_credentials():
    with patch.object(windows_secret_store.os, "name", "posix"):
        assert windows_secret_store.load_windows_binance_credentials() == {}

def test_missing_dpapi_files_returns_no_credentials(tmp_path):
    with patch.object(windows_secret_store.os, "name", "nt"), patch.object(
        windows_secret_store, "_secret_dir", return_value=tmp_path
    ):
        assert windows_secret_store.load_windows_binance_credentials() == {}

def test_runtime_env_is_not_overwritten():
    with patch.object(windows_secret_store, "load_windows_binance_credentials",
                      return_value={"BINANCE_API_KEY": "stored-key", "BINANCE_API_SECRET": "stored-secret"}), patch.dict(
        os.environ, {"BINANCE_API_KEY": "explicit-key"}, clear=False
    ):
        windows_secret_store.apply_windows_binance_credentials()
        assert os.environ["BINANCE_API_KEY"] == "explicit-key"
        assert os.environ["BINANCE_API_SECRET"] == "stored-secret"
