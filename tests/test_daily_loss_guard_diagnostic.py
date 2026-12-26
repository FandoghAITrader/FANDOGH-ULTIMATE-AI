from datetime import datetime, timezone

from daily_loss_guard_diagnostic import diagnose_records


def _closed_record(record_id, closed_at):
    return {
        "id": record_id,
        "market": "BTC/USD",
        "timeframe": "1h",
        "direction": "LONG",
        "status": "CLOSED",
        "mode": "PAPER_ONLY",
        "result": "LOSS",
        "evaluation_status": "STOP_LOSS_TOUCHED",
        "closed_at": closed_at,
        "entry": 100.0,
        "stop_loss": 90.0,
        "take_profits": [110.0, 120.0, 130.0],
        "highest_target_hit": 0,
    }


def test_diagnostic_identifies_missing_and_invalid_close_timestamps():
    now = datetime(2026, 12, 27, 12, tzinfo=timezone.utc)
    report = diagnose_records([
        _closed_record(1, None),
        _closed_record(2, "not-a-date"),
    ], now=now)

    assert report["summary"] == {
        "INVALID_CLOSED_AT": 1,
        "MISSING_CLOSED_AT": 1,
    }
    assert report["guard"]["blocked"] is True
    assert report["guard"]["reason"] == "UNMEASURED_SAME_DAY_CLOSED_TRADE"


def test_diagnostic_identifies_unmeasurable_today_trade_without_exposing_prices():
    now = datetime(2026, 12, 27, 12, tzinfo=timezone.utc)
    record = _closed_record(3, "2026-12-27T10:00:00+00:00")
    record["evaluation_status"] = "UNKNOWN"
    report = diagnose_records([record], now=now)

    item = report["closed_paper_records"][0]
    assert item["category"] == "GROSS_R_NOT_MEASURABLE"
    assert item["gross_r_available"] is False
    assert "entry" not in item
    assert "stop_loss" not in item
    assert "take_profits" not in item
