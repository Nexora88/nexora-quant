from app.account_snapshot import _asset_rows


def test_asset_rows_omits_empty_and_preserves_free_locked_values():
    assert _asset_rows([
        {"asset": "USDT", "free": "5.51", "locked": "0.10"},
        {"asset": "BTC", "free": "0", "locked": "0"},
        {"asset": "", "free": "1", "locked": "0"},
    ]) == [{"asset": "USDT", "free": "5.51", "locked": "0.10"}]


def test_asset_rows_handles_non_list_payload():
    assert _asset_rows(None) == []
