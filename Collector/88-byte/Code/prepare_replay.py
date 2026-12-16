#!/usr/bin/env python3
"""Validate a captured session against raw messages; optionally export FPGA records.

Usage: python prepare_replay.py ../Data/kraken_SESSION --export
Exit status 0 means checks passed, 1 means validation/export failed.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
from collections import Counter
from pathlib import Path

from market_data import FIELDS, NUMERIC_FIELDS, PAIRS, RECORD, pack_quote, quote_row, read_json, write_json


def sha256(path: Path) -> str:
    """Return a file's hexadecimal SHA-256 digest using bounded-size reads."""
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def validate(directory: Path) -> dict:
    """Check saved quotes against raw messages and write ``validation.json``.

    Stream the session files in ``directory``, checking schema, arrival order,
    per-connection snapshots, acknowledgements and manifest counts. Return a
    report with pass status, error samples, warnings and source-file hashes.
    Unreadable files and malformed metadata may raise rather than form a report.
    """
    errors: list[str] = []
    error_count = 0
    counts: Counter = Counter()
    last_pair: dict = {}
    maximum_gaps: dict = {symbol: 0 for symbol in PAIRS}
    initialised: set = set()
    acknowledgements: set = set()
    expected_acknowledgements: set = set()
    previous_mono = previous_utc = previous_connection = 0
    messages = quotes = missing_timestamps = exchange_regressions = clock_regressions = 0

    def fail(reason: str) -> None:
        """Count every validation failure while retaining at most 25 examples."""
        nonlocal error_count
        error_count += 1
        if len(errors) < 25:
            errors.append(reason)

    manifest = json.loads((directory / "manifest.json").read_text())
    if manifest.get("status") not in ("completed", "interrupted"):
        fail(f'Session not finalised successfully: {manifest.get("status")}')
    with (directory / "raw.jsonl").open(encoding="utf-8") as raw, \
         (directory / "quotes.csv").open(newline="", encoding="utf-8") as csv_file:
        reader = csv.DictReader(csv_file)
        if reader.fieldnames != list(FIELDS):
            fail("CSV header differs from schema")
        for line_number, line in enumerate(raw, 1):
            try:
                envelope = json.loads(line)
                messages += 1
                if envelope["message_sequence"] != messages:
                    fail(f"Non-contiguous raw message sequence at line {line_number}")
                mono, utc = envelope["receive_monotonic_ns"], envelope["receive_utc_ns"]
                connection = envelope["connection_id"]
                if connection < previous_connection or connection < 1:
                    fail(f"Invalid connection order at message {messages}")
                if mono < previous_mono:
                    fail(f"Monotonic receive time regressed at message {messages}")
                if utc < previous_utc:
                    # Wall-clock corrections are reported; replay uses monotonic time.
                    clock_regressions += 1
                previous_mono, previous_utc, previous_connection = mono, utc, connection
                message = read_json(envelope["payload"])
                if message.get("method") == "subscribe":
                    if not message.get("success"):
                        fail(f"Rejected subscription at message {messages}")
                    result = message.get("result", {})
                    if result.get("channel") == "ticker":
                        acknowledgements.add((connection, result.get("symbol")))
                if message.get("channel") != "ticker":
                    continue
                for data in message["data"]:
                    quotes += 1
                    expected = quote_row(data, message["type"], quotes, envelope)
                    # Rebuild each CSV row from its source message in arrival order.
                    actual = next(reader, None)
                    if actual != {key: str(value) for key, value in expected.items()}:
                        fail(f"CSV differs from raw feed at quote {quotes}")
                    symbol = expected["symbol"]
                    key = (connection, symbol)
                    # A reconnect invalidates snapshots from every earlier connection.
                    expected_acknowledgements.add(key)
                    if expected["type"] == "snapshot":
                        initialised.add(key)
                    elif key not in initialised:
                        fail(f"Update before snapshot: {key}")
                    counts[f'{symbol}:{expected["type"]}'] += 1
                    exchange = expected["exchange_timestamp_ns"]
                    if not exchange:
                        missing_timestamps += 1
                    if key in last_pair:
                        last_mono, last_exchange = last_pair[key]
                        maximum_gaps[symbol] = max(maximum_gaps[symbol], (mono - last_mono) / 1e9)
                        if exchange and last_exchange and exchange < last_exchange:
                            exchange_regressions += 1
                    last_pair[key] = mono, exchange
            except (ValueError, KeyError, TypeError, ArithmeticError) as error:
                fail(f"Invalid raw record at line {line_number}: {error}")
        if next(reader, None) is not None:
            fail("CSV has trailing rows absent from raw feed")
    if expected_acknowledgements - acknowledgements:
        fail("Missing successful ticker acknowledgements")
    for symbol in PAIRS:
        if not counts[f"{symbol}:snapshot"]:
            fail(f"No snapshot for {symbol}")
    if manifest.get("quotes") != quotes or manifest.get("messages") != messages:
        fail("Manifest counts differ from saved files")
    if manifest.get("counts") != dict(counts):
        fail("Manifest per-symbol counts differ from raw feed")
    if manifest.get("invalid_quotes"):
        fail("Collector rejected one or more quotes; inspect events and raw feed")
    interruptions = 0
    with (directory / "events.jsonl").open(encoding="utf-8") as stream:
        for line in stream:
            event = json.loads(line)
            interruptions += event["event"] == "interruption"
    warnings = []
    # These observations affect replay interpretation without failing validation.
    if interruptions:
        warnings.append(f"{interruptions} connection interruptions; reset all detector quotes on connection_id changes")
    if missing_timestamps:
        warnings.append(f"{missing_timestamps} quotes have no exchange timestamp; retained as missing (binary zero)")
    if exchange_regressions:
        warnings.append(f"{exchange_regressions} per-pair exchange timestamp regressions; preserve arrival order")
    if clock_regressions:
        warnings.append(f"{clock_regressions} local UTC clock regressions; use monotonic timing for replay")
    if any(not counts[f"{symbol}:update"] for symbol in PAIRS):
        warnings.append("At least one pair has no updates; collect longer for a useful research dataset")
    report = {"passed": not error_count, "errors": errors, "error_count": error_count,
              "warnings": warnings, "messages": messages, "quotes": quotes, "counts": dict(counts),
              "connection_interruptions": interruptions, "missing_exchange_timestamps": missing_timestamps,
              "max_observed_quote_interval_seconds": maximum_gaps,
              "limitation": "BBO is event-driven and has no exchange sequence number. Quiet periods do not prove loss; checks cannot prove every exchange event was delivered.",
              "sha256": {name: sha256(directory / name)
                         for name in ("raw.jsonl", "quotes.csv", "events.jsonl", "manifest.json")}}
    write_json(directory / "validation.json", report)
    return report


def export(directory: Path, price_decimals: int, quantity_decimals: int) -> dict:
    """Export CSV quotes as exact fixed-point records and return their schema.

    The decimal arguments specify fractional precision for prices and quantities.
    Write ``quotes.bin`` and ``binary_schema.json`` in ``directory``, refusing
    existing exports. Invalid scaling raises without rounding. A partial binary
    may remain on failure. Call ``validate`` first to establish source integrity.
    """
    target = directory / "quotes.bin"
    metadata_path = directory / "binary_schema.json"
    if target.exists() or metadata_path.exists():
        raise FileExistsError("Binary export already exists; use another session or archive the previous export")
    temp = directory / "quotes.bin.partial"
    records = 0
    try:
        with temp.open("xb") as output, (directory / "quotes.csv").open(newline="", encoding="utf-8") as source:
            for row in csv.DictReader(source):
                output.write(pack_quote(row, price_decimals, quantity_decimals))
                records += 1
        # Publish the binary only after all rows have been packed successfully.
        temp.replace(target)
    except Exception:
        # Keep any pre-existing partial file: it may belong to another interrupted export.
        raise
    metadata = {
        "schema_version": 1, "record_bytes": RECORD.size, "struct_format": RECORD.format,
        "byte_order": "little", "records": records, "header_bytes": 0,
        "price_scale": 10 ** price_decimals, "quantity_scale": 10 ** quantity_decimals,
        "rounding": "none: inexact values and uint64 overflow are rejected",
        "pair_ids": {str(index): symbol for index, symbol in enumerate(PAIRS)},
        "fields": [
            {"name": name, "offset": offset, "type": dtype}
            for name, offset, dtype in [
                ("sequence", 0, "uint64"), ("message_sequence", 8, "uint64"),
                ("receive_utc_ns", 16, "uint64"), ("receive_monotonic_ns", 24, "uint64"),
                ("exchange_timestamp_ns", 32, "uint64"), ("connection_id", 40, "uint32"),
                ("pair_id", 44, "uint32"), ("flags", 48, "uint32"), ("reserved", 52, "uint32"),
                ("bid", 56, "uint64"), ("ask", 64, "uint64"),
                ("bid_qty", 72, "uint64"), ("ask_qty", 80, "uint64")]],
        "flags": "bit 0: snapshot; remaining bits zero", "reserved": 0,
        "missing_exchange_timestamp": 0,
        "replay_rule": "Preserve sequence order. On connection_id change clear all three cached quotes; wait for all three snapshots before evaluating the triangle.",
        "binary_sha256": sha256(target), "source_csv_sha256": sha256(directory / "quotes.csv"),
    }
    write_json(metadata_path, metadata)
    return metadata


def main() -> int:
    """Validate the selected session, optionally export it and return an exit code."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("session", type=Path)
    parser.add_argument("--export", action="store_true")
    parser.add_argument("--price-decimals", type=int, choices=range(13), default=8)
    parser.add_argument("--quantity-decimals", type=int, choices=range(13), default=8)
    args = parser.parse_args()
    try:
        report = validate(args.session)
        print(json.dumps(report, indent=2))
        if not report["passed"]:
            return 1
        if args.export:
            metadata = export(args.session, args.price_decimals, args.quantity_decimals)
            print(f'Exported {metadata["records"]} records of {metadata["record_bytes"]} bytes')
    except (OSError, ValueError, KeyError, ArithmeticError) as error:
        parser.exit(1, f"Error: {error}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
