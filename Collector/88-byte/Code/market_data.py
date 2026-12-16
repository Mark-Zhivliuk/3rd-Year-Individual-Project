"""Shared, exact-decimal schema for Kraken quotes and FPGA replay records."""
from __future__ import annotations

import json
import re
import struct
from datetime import datetime, timezone
from decimal import Decimal, localcontext
from pathlib import Path

# Tuple order also defines the stable pair identifiers in binary replay records.
PAIRS = ("BTC/USD", "ETH/BTC", "ETH/USD")
ENDPOINT = "wss://ws.kraken.com/v2"
FIELDS = (
    "sequence", "message_sequence", "connection_id", "symbol", "type",
    "exchange_timestamp", "exchange_timestamp_ns", "receive_utc_ns",
    "receive_monotonic_ns", "bid", "ask", "bid_qty", "ask_qty",
)
NUMERIC_FIELDS = ("bid", "ask", "bid_qty", "ask_qty")
# Little endian, 88 bytes; prepare_replay.export writes field offsets and units.
RECORD = struct.Struct("<QQQQQIIIIQQQQ")


def utc_now() -> str:
    """Return the current timezone-aware UTC time as an ISO 8601 string."""
    return datetime.now(timezone.utc).isoformat()


def read_json(text: str) -> dict:
    """Decode JSON with exact decimal fractions, rejecting NaN and infinities.

    Feed callers expect an object; this helper leaves the top-level type check
    to the caller. Integer tokens retain Python's normal integer type.
    """
    def reject_constant(value: str) -> None:
        """Reject non-standard numeric constants accepted by the JSON decoder."""
        raise ValueError(f"Non-finite JSON number: {value}")
    return json.loads(text, parse_float=Decimal, parse_constant=reject_constant)


def write_json(path: Path, value: dict) -> None:
    """Atomically replace a small metadata document (decimal metadata as strings)."""
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(value, indent=2, default=str) + "\n", encoding="utf-8")
    temp.replace(path)


def timestamp_ns(value: str) -> int:
    """Convert a UTC RFC3339 timestamp ending in ``Z`` to Unix nanoseconds.

    Accept zero to nine fractional digits without losing precision. Raise
    ``ValueError`` for an unsupported format or invalid calendar date.
    """
    match = re.fullmatch(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d{1,9}))?Z", value)
    if not match:
        raise ValueError(f"Invalid UTC exchange timestamp: {value!r}")
    base = datetime.strptime(match[1], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
    delta = base - epoch
    # Integer arithmetic preserves digits that datetime's microseconds cannot hold.
    return (delta.days * 86400 + delta.seconds) * 10**9 + int((match[2] or "").ljust(9, "0"))


def quote_row(data: dict, kind: str, sequence: int, envelope: dict) -> dict:
    """Validate one ticker item and return a row in the shared CSV schema.

    ``kind`` must be ``snapshot`` or ``update``; ``sequence`` is the quote's
    arrival index. ``envelope`` supplies message, connection and receipt-time
    provenance. Prices and quantities must be finite and positive, with bid
    below ask. Missing exchange timestamps remain empty strings. Invalid or
    missing required fields raise validation or lookup errors.
    """
    if data.get("symbol") not in PAIRS or kind not in ("snapshot", "update"):
        raise ValueError("Unexpected symbol or message type")
    values = {key: Decimal(str(data[key])) for key in NUMERIC_FIELDS}
    if any(not number.is_finite() or number <= 0 for number in values.values()):
        raise ValueError("Prices and quantities must be finite and positive")
    if values["bid"] >= values["ask"]:
        raise ValueError("Locked or crossed quote")
    stamp = data.get("timestamp", "")
    row = {
        "sequence": sequence, "message_sequence": envelope["message_sequence"],
        "connection_id": envelope["connection_id"], "symbol": data["symbol"],
        "type": kind, "exchange_timestamp": stamp,
        "exchange_timestamp_ns": timestamp_ns(stamp) if stamp else "",
        "receive_utc_ns": envelope["receive_utc_ns"],
        "receive_monotonic_ns": envelope["receive_monotonic_ns"],
    }
    # Plain decimal strings avoid binary floats and scientific notation in CSV.
    row.update({key: format(number, "f") for key, number in values.items()})
    return row


def scaled_uint64(value: str, decimals: int) -> int:
    """Scale a positive decimal string by ``10 ** decimals`` without rounding.

    ``decimals`` is the non-negative fractional precision chosen for export.
    Raise ``ValueError`` for non-finite or non-positive values, inexact scaling
    or values outside the unsigned 64-bit range.
    """
    number = Decimal(value)
    if not number.is_finite() or number <= 0:
        raise ValueError("Fixed-point values must be finite and positive")
    with localcontext() as context:
        # Allow enough working precision to detect inexact scaling before casting.
        context.prec = max(50, len(number.as_tuple().digits) + decimals + 2)
        scaled = number * (10 ** decimals)
    if scaled != scaled.to_integral_value():
        raise ValueError(f"{value} cannot be represented exactly at 10^{decimals}; increase precision")
    if scaled >= 2**64:
        raise ValueError(f"uint64 overflow: {value} at 10^{decimals}")
    return int(scaled)


def pack_quote(row: dict, price_decimals: int = 8, quantity_decimals: int = 8) -> bytes:
    """Encode a validated CSV-style quote row as one 88-byte replay record.

    Prices and quantities use their respective decimal scales and must be
    exactly representable as uint64 values. A missing exchange timestamp is
    encoded as zero; flag bit 0 marks snapshots and the reserved word is zero.
    """
    return RECORD.pack(
        int(row["sequence"]), int(row["message_sequence"]),
        int(row["receive_utc_ns"]), int(row["receive_monotonic_ns"]),
        int(row["exchange_timestamp_ns"] or 0), int(row["connection_id"]),
        PAIRS.index(row["symbol"]), int(row["type"] == "snapshot"), 0,
        *(scaled_uint64(row[key], price_decimals if key in ("bid", "ask") else quantity_decimals)
          for key in NUMERIC_FIELDS),
    )
