"""Public WebSocket snapshot validation and a hermetic network boundary test."""

from __future__ import annotations

import asyncio
import copy
import json
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import aiohttp
import pytest

from perps_worker import bitnomial_book as book
from perps_worker import replay
from perps_worker.venues.base import VenueError

SYMBOL = "PBTCUCZ50"


def envelope() -> dict[str, Any]:
    path = Path(__file__).parent / "fixtures" / "venues" / "bitnomial_book_synthetic.json"
    body: dict[str, Any] = json.loads(path.read_text())["body"]
    return body


def test_snapshot_replay_sorted_and_native_units(monkeypatch: pytest.MonkeyPatch) -> None:
    def no_network(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("replay must not connect")

    monkeypatch.setattr(aiohttp, "ClientSession", no_network)
    assert book.snapshot(SYMBOL) == ([(14450.0, 2.0), (14440.0, 5.0)], [(14451.0, 3.0), (14460.0, 4.0)])


@pytest.mark.parametrize(
    ("section", "field", "value", "error"),
    [
        ("book", "type", "level", "type or symbol"),
        ("book", "symbol", "OTHER", "type or symbol"),
        ("book", "timestamp", "bad", "invalid source timestamp"),
        ("book", "timestamp", "2026-12-01T00:00:00", "timezone"),
        ("book", "ack_id", "0", "closed"),
        ("book", "ack_id", "-1", "ack_id"),
        ("book", "ack_id", 123, "ack_id"),
        ("book", "bids", [[14451, 1]], "crossed or locked"),
        ("book", "bids", [[14450, 1], [14450, 2]], "duplicate"),
        ("book", "bids", [[14450, -1]], "nonpositive"),
        ("book", "bids", [[14450, float("nan")]], "nonfinite"),
        ("book", "bids", [[float("inf"), 1]], "nonfinite"),
        ("book", "bids", [[14450, True]], "numbers"),
        ("book", "bids", [[14450, "1"]], "numbers"),
        ("book", "bids", [[14450.5, 1]], "whole ticks"),
        ("book", "bids", [[14450, 0.5]], "whole contracts"),
        ("book", "bids", [[14450]], "malformed"),
        ("book", "bids", {}, "malformed"),
        ("status", "state", "Halt", "not Open"),
        ("status", "state", "Close", "not Open"),
        ("status", "symbol", "OTHER", "market status"),
    ],
)
def test_rejects_invalid_or_nontrading_snapshot(section: str, field: str, value: Any, error: str) -> None:
    body = envelope()
    body[section][field] = value
    with pytest.raises(VenueError, match=error):
        book.validate_snapshot(body, SYMBOL)


def test_empty_sides_are_valid_and_missing_status_is_not() -> None:
    body = envelope()
    body["book"]["bids"] = []
    body["book"]["asks"] = []
    assert book.validate_snapshot(body, SYMBOL) == ([], [])
    body.pop("status")
    with pytest.raises(VenueError, match="market status"):
        book.validate_snapshot(body, SYMBOL)


class Socket:
    def __init__(self, messages: list[Any]) -> None:
        self.messages = messages
        self.sent: list[dict[str, Any]] = []

    async def __aenter__(self) -> Socket:
        return self

    async def __aexit__(self, *args: Any) -> None:
        pass

    async def send_json(self, message: dict[str, Any]) -> None:
        self.sent.append(message)

    async def __aiter__(self) -> AsyncIterator[SimpleNamespace]:
        for message in self.messages:
            yield SimpleNamespace(type=aiohttp.WSMsgType.TEXT, data=json.dumps(message))


class Session:
    def __init__(self, socket: Socket) -> None:
        self.socket = socket

    async def __aenter__(self) -> Session:
        return self

    async def __aexit__(self, *args: Any) -> None:
        pass

    def ws_connect(self, url: str, **kwargs: Any) -> Socket:
        assert url == "wss://bitnomial.com/exchange/ws"
        assert kwargs["max_msg_size"] == book.MAX_MESSAGE_BYTES
        assert set(kwargs) == {"timeout", "max_msg_size"}
        return self.socket


def install_socket(monkeypatch: pytest.MonkeyPatch, messages: list[Any]) -> Socket:
    socket = Socket(messages)
    monkeypatch.setattr(aiohttp, "ClientSession", lambda **kwargs: Session(socket))
    return socket


def test_live_boundary_only_subscribes_and_records_source(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    body = envelope()
    delta = {"type": "level", "symbol": SYMBOL, "ack_id": "12344"}
    socket = install_socket(monkeypatch, [delta, body["status"], body["book"]])
    monkeypatch.delenv(replay.FIXTURES_ENV)
    monkeypatch.setenv(replay.RECORD_ENV, str(tmp_path))
    assert book.snapshot(SYMBOL)[0][0] == (14450.0, 2.0)
    assert socket.sent == [book.subscription(SYMBOL)]
    saved = json.loads(next(tmp_path.glob("*.json")).read_text())["body"]
    assert saved["book"] == body["book"]
    assert saved["status"] == body["status"]
    assert saved["received_at"] == "2026-11-13T01:20:00+00:00"


@pytest.mark.parametrize("messages", [[], [{"type": "disconnect"}], [{"type": "book", "symbol": "WRONG"}], [None]])
def test_socket_close_and_unexpected_messages_fail(monkeypatch: pytest.MonkeyPatch, messages: list[Any]) -> None:
    install_socket(monkeypatch, messages)
    with pytest.raises(VenueError):
        asyncio.run(book._receive(SYMBOL))


def test_delta_between_snapshot_and_status_cannot_silently_stale_the_book(monkeypatch: pytest.MonkeyPatch) -> None:
    body = envelope()
    delta = {"type": "level", "symbol": SYMBOL, "ack_id": "12346"}
    install_socket(monkeypatch, [body["book"], delta, body["status"]])
    with pytest.raises(VenueError, match="book changed"):
        asyncio.run(book._receive(SYMBOL))
    old_delta = copy.deepcopy(delta)
    old_delta["ack_id"] = "12344"
    install_socket(monkeypatch, [body["book"], old_delta, body["status"]])
    assert asyncio.run(book._receive(SYMBOL))["book"] == body["book"]


def test_timeout_is_clear_and_never_returns_marks(monkeypatch: pytest.MonkeyPatch) -> None:
    async def timeout(symbol: str) -> dict[str, Any]:
        raise TimeoutError

    monkeypatch.delenv(replay.FIXTURES_ENV)
    monkeypatch.setattr(book, "_receive", timeout)
    with pytest.raises(VenueError, match="unavailable within timeout"):
        book.snapshot(SYMBOL)
