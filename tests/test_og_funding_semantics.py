from datetime import UTC, datetime, timedelta

import pytest

from perps_worker.venues.og import OgAdapter, history_settlement_time, instrument_from_row


def test_hourly_history_maps_to_previous_settlement_boundary() -> None:
    t = datetime(2026, 12, 1, 16, tzinfo=UTC)
    assert history_settlement_time(t) == t - timedelta(hours=8)
    for hour in range(1, 9):
        assert history_settlement_time(t + timedelta(hours=hour)) == t


def test_historical_endpoint_reads_first_following_hour(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = OgAdapter()
    inst = instrument_from_row({"symbol": "HYPE-USD-PERP"})
    t = datetime(2026, 11, 12, 16, tzinfo=UTC)
    calls = []

    def samples(name: str, kind: str, **kwargs: object) -> list[tuple[datetime, float]]:
        calls.append((kind, kwargs))
        return [(t, 0.0001), (t + timedelta(hours=1), 0.000188398)]

    monkeypatch.setattr(adapter, "_valuations", samples)
    points = adapter.funding([inst], t, t)
    assert [(p.funding_time, p.rate) for p in points] == [(t, 0.000188398)]
    assert calls[0][1]["end"] == t + timedelta(hours=1, milliseconds=1)


def test_repeated_history_is_not_multiple_payments(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = OgAdapter()
    inst = instrument_from_row({"symbol": "HYPE-USD-PERP"})
    t = datetime(2026, 11, 12, 8, tzinfo=UTC)
    monkeypatch.setattr(
        adapter, "_valuations", lambda *a, **kw: [(t + timedelta(hours=h), 0.000188398) for h in range(1, 9)]
    )
    points = adapter.funding([inst], t, t + timedelta(hours=7))
    assert len(points) == 1 and points[0].funding_time == t


def test_conflicting_history_fails_instead_of_inventing_payment(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = OgAdapter()
    inst = instrument_from_row({"symbol": "HYPE-USD-PERP"})
    t = datetime(2026, 11, 12, 8, tzinfo=UTC)
    monkeypatch.setattr(
        adapter, "_valuations", lambda *a, **kw: [(t + timedelta(hours=1), 0.0001), (t + timedelta(hours=2), 0.0002)]
    )
    with pytest.raises(Exception, match="inconsistent funding samples"):
        adapter.funding([inst], t, t + timedelta(hours=7))


def test_latest_current_estimate_replaces_previous_window_rate(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = OgAdapter()
    inst = instrument_from_row({"symbol": "HYPE-USD-PERP"})
    now = datetime(2026, 12, 2, 3, tzinfo=UTC)
    calls = []

    def samples(name: str, kind: str, **kwargs: object) -> list[tuple[datetime, float]]:
        calls.append(kwargs)
        return [(now - timedelta(minutes=1), 0.0003)]

    monkeypatch.setattr(adapter, "_valuations", samples)
    p = adapter._next_rate(inst, now)
    assert p is not None and p.funding_time == now.replace(hour=8)
    assert p.rate == 0.0003 and not p.is_final
    assert calls[0]["end"] == now + timedelta(milliseconds=1)


def test_previous_window_estimate_is_not_current_forecast(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = OgAdapter()
    inst = instrument_from_row({"symbol": "HYPE-USD-PERP"})
    now = datetime(2026, 12, 2, 3, tzinfo=UTC)
    monkeypatch.setattr(adapter, "_valuations", lambda *a, **kw: [(now.replace(hour=0) - timedelta(seconds=1), 0.0001)])
    assert adapter._next_rate(inst, now) is None


def test_latest_settlement_uses_current_rate_before_hourly_publication(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = OgAdapter()
    inst = instrument_from_row({"symbol": "HYPE-USD-PERP"})
    now = datetime(2026, 12, 2, 0, 5, tzinfo=UTC)
    monkeypatch.setattr("perps_worker.venues.og.replay.now", lambda: now)
    t = now.replace(minute=0)

    def samples(name: str, kind: str, **kwargs: object) -> list[tuple[datetime, float]]:
        return [(t, 0.000188398)] if kind == "funding_hist" else [(t + timedelta(milliseconds=5), 0.0001)]

    monkeypatch.setattr(adapter, "_valuations", samples)
    points = adapter.funding([inst], t, now)
    assert [(p.funding_time, p.rate) for p in points] == [(t, 0.0001)]
