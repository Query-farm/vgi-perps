"""Public Bitnomial WebSocket snapshot chokepoint; never accepts arbitrary messages.

Only a fixed ``subscribe`` to public book/status channels can be sent. The URL
cannot be overridden and no credentials are read. Full source messages, ack IDs,
source timestamps and local receipt time are preserved by the replay recorder.
The source timestamp describes the last book event, not the connection time.
"""

from __future__ import annotations

import asyncio
import json
import math
import re
from datetime import datetime
from typing import Any

import aiohttp

from . import replay
from .venues.base import VenueError

URL = "wss://bitnomial.com/exchange/ws"
TIMEOUT_SECONDS = 20.0
MAX_MESSAGE_BYTES = 2 * 1024 * 1024
SNAPSHOT_ATTEMPTS = 3  # retries only the "book changed before market status" race


def subscription(symbol: str) -> dict[str, Any]:
    """Build the sole permitted public message after validating one exact symbol."""
    if re.fullmatch(r"[A-Z][A-Z0-9]{2,31}", symbol) is None:
        raise VenueError("bitnomial: invalid book symbol")
    return {
        "type": "subscribe",
        "product_codes": [],
        "channels": [{"name": channel, "product_codes": [symbol]} for channel in ("book", "status")],
    }


def request_key(symbol: str) -> str:
    """Stable fixture key for the public snapshot request."""
    subscription(symbol)
    return f"WS {URL} book+status {symbol}"


def _timestamp(value: Any) -> None:
    if not isinstance(value, str):
        raise VenueError("bitnomial: missing source timestamp")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise VenueError("bitnomial: invalid source timestamp") from exc
    if parsed.utcoffset() is None:
        raise VenueError("bitnomial: source timestamp needs a timezone")


def _ack(value: Any) -> int:
    if not isinstance(value, str) or re.fullmatch(r"[0-9]+", value) is None:
        raise VenueError("bitnomial: invalid source ack_id")
    return int(value)


def _levels(value: Any) -> list[tuple[float, float]]:
    if not isinstance(value, list):
        raise VenueError("bitnomial: malformed book levels")
    result = []
    seen = set()
    for level in value:
        if not isinstance(level, list) or len(level) != 2:
            raise VenueError("bitnomial: malformed book level")
        if any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in level):
            raise VenueError("bitnomial: book prices and quantities must be numbers")
        price, quantity = float(level[0]), float(level[1])
        if not math.isfinite(price) or not math.isfinite(quantity) or price <= 0 or quantity <= 0:
            raise VenueError("bitnomial: nonpositive or nonfinite book level")
        if not price.is_integer() or not quantity.is_integer():
            raise VenueError("bitnomial: prices must be whole ticks and quantities whole contracts")
        if price in seen:
            raise VenueError("bitnomial: duplicate book price")
        seen.add(price)
        result.append((price, quantity))
    return result


def validate_snapshot(body: Any, symbol: str) -> tuple[list[tuple[float, float]], list[tuple[float, float]]]:
    """Validate full snapshot envelope and return best-first native tick levels.

    Empty sides are valid illiquid books. A closed or halted market fails, rather
    than exposing a persisted book as though matching were available. Initial
    status delivery is required; an absent status fails closed at the timeout.
    """
    if not isinstance(body, dict) or not isinstance(body.get("book"), dict):
        raise VenueError("bitnomial: missing full book snapshot")
    book = body["book"]
    status = body.get("status")
    if book.get("type") != "book" or book.get("symbol") != symbol:
        raise VenueError("bitnomial: unexpected book type or symbol")
    _timestamp(book.get("timestamp"))
    _timestamp(body.get("received_at"))
    if _ack(book.get("ack_id")) == 0:
        raise VenueError("bitnomial: market closed (book ack_id=0)")
    if not isinstance(status, dict) or status.get("type") != "status" or status.get("symbol") != symbol:
        raise VenueError("bitnomial: missing market status")
    _timestamp(status.get("timestamp"))
    _ack(status.get("ack_id"))
    if status.get("state") != "Open":
        raise VenueError("bitnomial: market is not Open")
    bids = sorted(_levels(book.get("bids")), reverse=True)
    asks = sorted(_levels(book.get("asks")))
    if bids and asks and bids[0][0] >= asks[0][0]:
        raise VenueError("bitnomial: crossed or locked book snapshot")
    return bids, asks


async def _receive(symbol: str) -> dict[str, Any]:
    body: dict[str, Any] = {}
    async with asyncio.timeout(TIMEOUT_SECONDS):
        async with (
            aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=TIMEOUT_SECONDS)) as session,
            session.ws_connect(
                URL,
                timeout=aiohttp.ClientWSTimeout(ws_receive=TIMEOUT_SECONDS, ws_close=1),
                max_msg_size=MAX_MESSAGE_BYTES,
            ) as ws,
        ):
            await ws.send_json(subscription(symbol))
            async for frame in ws:
                if frame.type != aiohttp.WSMsgType.TEXT:
                    raise VenueError("bitnomial: unexpected WebSocket frame before snapshot")
                try:
                    message = json.loads(frame.data)
                except (ValueError, TypeError) as exc:
                    raise VenueError("bitnomial: malformed WebSocket JSON") from exc
                if not isinstance(message, dict):
                    raise VenueError("bitnomial: malformed WebSocket message")
                kind = message.get("type")
                if kind not in {"book", "status", "level"}:
                    raise VenueError("bitnomial: unexpected WebSocket message type")
                if message.get("symbol") != symbol:
                    raise VenueError("bitnomial: unexpected WebSocket symbol")
                # A delta is not a complete snapshot; never synthesize one.
                if kind == "level":
                    if "book" in body and _ack(message.get("ack_id")) > _ack(body["book"].get("ack_id")):
                        raise VenueError("bitnomial: book changed before market status; retry snapshot")
                    continue
                body[str(kind)] = message
                body["received_at"] = replay.now().isoformat()
                if "book" in body and "status" in body:
                    return body
    raise VenueError("bitnomial: WebSocket closed before book and market status")


def snapshot(symbol: str) -> tuple[list[tuple[float, float]], list[tuple[float, float]]]:
    """Fetch one public snapshot, recording source evidence when configured."""
    key = request_key(symbol)
    recorded = replay.lookup(key)
    if recorded is not None:
        body = recorded.body
    else:
        for attempt in range(SNAPSHOT_ATTEMPTS):
            try:
                body = asyncio.run(_receive(symbol))
                break
            except (TimeoutError, aiohttp.ClientError) as exc:
                raise VenueError("bitnomial: public book/status snapshot unavailable within timeout") from exc
            except VenueError as exc:
                # A level update raced the status message: the snapshot is unusable, but a fresh one usually works.
                if "retry snapshot" not in str(exc) or attempt == SNAPSHOT_ATTEMPTS - 1:
                    raise
        replay.record(key, 200, body)
    return validate_snapshot(body, symbol)
