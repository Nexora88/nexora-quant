from scripts import download_binance_klines as downloader


def test_download_symbol_paginates_and_deduplicates(monkeypatch):
    first = [[i * 300000, "1", "1.1", "0.9", "1", "10", i * 300000 + 299999] for i in range(1000)]
    second = [first[-1], [1000 * 300000, "1", "1.1", "0.9", "1", "12", 1001 * 300000 - 1]]
    batches = iter([first, second])
    monkeypatch.setattr(downloader, "_get_json", lambda *_args, **_kwargs: next(batches))
    rows = downloader.download_symbol("BTCUSDT", "5m", 0, 1001 * 300000)
    assert len(rows) == 1001
    assert rows[0][0] == 0
    assert rows[-1][0] == 1000 * 300000


def test_interval_mapping_and_csv_fields_are_stable():
    assert downloader.INTERVAL_MS["5m"] == 300000
    assert downloader.FIELDS == ("timestamp", "open", "high", "low", "close", "volume")
