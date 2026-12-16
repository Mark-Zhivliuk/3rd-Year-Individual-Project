#!/usr/bin/env python3
"""Record the weekly-report triangle from Kraken's public BBO ticker feed.

Usage: python collect_kraken.py --duration 3600
Only public subscriptions are sent. No credentials or trading endpoints are used.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import logging
import math
import os
import platform
import random
import signal
import threading
import time
import uuid
from collections import Counter
from contextlib import ExitStack
from pathlib import Path

from websockets.version import version as websockets_version
from websockets.exceptions import ConnectionClosed, InvalidHandshake
from websockets.sync.client import connect

from market_data import ENDPOINT, FIELDS, PAIRS, quote_row, read_json, utc_now, write_json

LOG = logging.getLogger("kraken")


class FeedError(Exception):
    """Recoverable interruption; discard cached state and request new snapshots."""


class ConfigurationError(Exception):
    """Non-retryable subscription or pair-availability problem."""


class Collector:
    """Capture public quotes, raw messages and diagnostics for one recording.

    Quote and message sequences span reconnects; each connection must obtain
    fresh instrument metadata and quote snapshots before accepting updates.
    """

    def __init__(self, directory: Path, duration: float, max_reconnects: int):
        """Initialise a capture targeting an existing output directory.

        Args:
            directory: Session directory in which ``run`` creates output files.
            duration: Total seconds allowed, including setup and retry delays.
            max_reconnects: Maximum number of retries after connection failures.
        """
        self.directory = directory
        self.duration = duration
        self.max_reconnects = max_reconnects
        self.stop = threading.Event()
        self.message_sequence = 0
        self.sequence = 0
        self.connection_id = 0
        self.counts: Counter = Counter()
        self.reconnects = 0
        self.invalid = 0
        self.interrupted = False

    def event(self, name: str, **details) -> None:
        """Write and flush a timestamped event, logging significant events too.

        The events stream must already be open. Extra details are included in
        the JSON record alongside the current connection identifier.
        """
        self.events.write(json.dumps({"event": name, "utc": utc_now(),
            "monotonic_ns": time.monotonic_ns(), "connection_id": self.connection_id,
            **details}, default=str) + "\n")
        self.events.flush()
        if name not in ("sent", "subscription_ack"):
            LOG.info("%s %s", name, details)

    def send(self, websocket, method: str, params: dict) -> None:
        """Record an outgoing request, then send its JSON on the open socket."""
        self.event("sent", method=method, params=params)
        websocket.send(json.dumps({"method": method, "params": params}))

    def flush(self) -> None:
        """Flush raw-message and quote buffers to their open file streams."""
        self.raw.flush()
        self.csv_file.flush()

    def session(self, deadline: float) -> None:
        """Validate instruments and stream quotes over one WebSocket connection.

        ``deadline`` is an absolute ``time.monotonic()`` value. Stop when it is
        reached or the stop event is set. Raise ``FeedError`` for invalid feed
        state and ``ConfigurationError`` for rejected or unavailable pairs;
        socket and file errors propagate to ``run``.
        """
        with connect(ENDPOINT, open_timeout=10, close_timeout=3,
                     ping_interval=20, ping_timeout=20, max_queue=64,
                     max_size=8 * 1024 * 1024, compression=None) as websocket:
            self.event("connected")
            self.send(websocket, "subscribe", {"channel": "instrument", "snapshot": True})
            ready = False
            # Readiness belongs to this connection; prior snapshots cannot be reused.
            snapshots: set[str] = set()
            acknowledgements: set[str] = set()
            setup_deadline = time.monotonic() + 30
            last_message = last_flush = time.monotonic()
            while not self.stop.is_set() and time.monotonic() < deadline:
                now = time.monotonic()
                if now - last_flush >= 1:
                    self.flush()
                    last_flush = now
                if now - last_message > 20:
                    raise FeedError("No feed messages or heartbeats for 20 seconds")
                if now > setup_deadline and (snapshots != set(PAIRS) or acknowledgements != set(PAIRS)):
                    raise FeedError("Timed out waiting for all subscriptions and initial snapshots")
                try:
                    payload = websocket.recv(timeout=min(1, max(0.001, deadline - now)))
                except TimeoutError:
                    continue
                # Application receipt time, before JSON parsing or file writes; not NIC time.
                receive_utc_ns = time.time_ns()
                receive_monotonic_ns = time.monotonic_ns()
                last_message = time.monotonic()
                if isinstance(payload, bytes):
                    payload = payload.decode("utf-8")
                self.message_sequence += 1
                envelope = {"message_sequence": self.message_sequence,
                    "connection_id": self.connection_id, "receive_utc_ns": receive_utc_ns,
                    "receive_monotonic_ns": receive_monotonic_ns, "payload": payload}
                # The original JSON text, including numeric spelling, is preserved verbatim.
                self.raw.write(json.dumps(envelope, separators=(",", ":")) + "\n")
                try:
                    message = read_json(payload)
                    if not isinstance(message, dict):
                        raise ValueError("Expected a JSON object")
                except (ValueError, TypeError) as error:
                    raise FeedError(f"Malformed message: {error}") from error
                if message.get("method"):
                    # Subscription replies are control messages, not quote data.
                    self.event("subscription_ack", response=message)
                    if message.get("success") is False:
                        raise ConfigurationError(str(message.get("error", message)))
                    result = message.get("result", {})
                    if message.get("method") == "subscribe" and result.get("channel") == "ticker":
                        acknowledgements.add(result.get("symbol"))
                    continue
                channel = message.get("channel")
                if channel == "status":
                    self.event("exchange_status", data=message.get("data"))
                    if any(item.get("system") != "online" for item in message.get("data", [])):
                        raise FeedError("Exchange is not online")
                elif channel == "instrument" and not ready and message.get("type") == "snapshot":
                    instruments = {p["symbol"]: p for p in message["data"]["pairs"]}
                    missing = set(PAIRS) - instruments.keys()
                    if missing:
                        raise ConfigurationError(f"Pairs unavailable: {sorted(missing)}")
                    selected = {symbol: instruments[symbol] for symbol in PAIRS}
                    # Save the exact instrument metadata used to admit this connection.
                    write_json(self.directory / f"instruments_{self.connection_id:04d}.json", selected)
                    if any(pair.get("status") != "online" for pair in selected.values()):
                        raise FeedError("A selected instrument is not online")
                    self.send(websocket, "unsubscribe", {"channel": "instrument"})
                    self.send(websocket, "subscribe", {"channel": "ticker", "symbol": list(PAIRS),
                                                       "event_trigger": "bbo", "snapshot": True})
                    ready = True
                elif channel == "ticker":
                    for data in message.get("data", []):
                        try:
                            if not ready:
                                raise ValueError("Ticker received before instrument validation")
                            if message.get("type") == "update" and data.get("symbol") not in snapshots:
                                raise ValueError("Update received before snapshot")
                            row = quote_row(data, message.get("type", ""), self.sequence + 1, envelope)
                        except (KeyError, ValueError, TypeError, ArithmeticError) as error:
                            self.invalid += 1
                            self.event("invalid_quote", message_sequence=self.message_sequence, reason=str(error))
                            raise FeedError(f"Invalid quote: {error}") from error
                        self.writer.writerow(row)
                        self.sequence += 1
                        self.counts[f'{row["symbol"]}:{row["type"]}'] += 1
                        if row["type"] == "snapshot":
                            snapshots.add(row["symbol"])
                    if snapshots == set(PAIRS) and not getattr(self, "logged_ready", False):
                        self.event("all_pairs_initialised")
                        self.logged_ready = True
            self.event("connection_finished", snapshots=sorted(snapshots),
                       acknowledgements=sorted(acknowledgements))

    def run(self) -> int:
        """Record the session, retry recoverable failures and finalise metadata.

        Create raw JSONL, quote CSV and event files exclusively, and update the
        manifest with final counts and status. Return 1 for a failed capture or
        0 for a completed or interrupted capture with snapshots for every pair.
        Output setup and finalisation errors may propagate to the caller.
        """
        start = time.monotonic()
        deadline = start + self.duration
        manifest = {"schema_version": 1, "started_utc": utc_now(), "status": "running",
                    "endpoint": ENDPOINT, "pairs": PAIRS, "channel": "ticker", "event_trigger": "bbo",
                    "requested_seconds": self.duration, "python": platform.python_version(),
                    "websockets": websockets_version, "platform": platform.platform(),
                    "source_sha256": {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                                      for p in Path(__file__).parent.glob("*.py")}}
        write_json(self.directory / "manifest.json", manifest)
        error_text = None
        with ExitStack() as stack:
            self.raw = stack.enter_context((self.directory / "raw.jsonl").open("x", encoding="utf-8"))
            self.events = stack.enter_context((self.directory / "events.jsonl").open("x", encoding="utf-8"))
            self.csv_file = stack.enter_context((self.directory / "quotes.csv").open("x", newline="", encoding="utf-8"))
            self.writer = csv.DictWriter(self.csv_file, fieldnames=FIELDS)
            self.writer.writeheader()
            try:
                while not self.stop.is_set() and time.monotonic() < deadline:
                    self.connection_id += 1
                    self.logged_ready = False
                    try:
                        self.session(deadline)
                    except (ConnectionClosed, InvalidHandshake, OSError, TimeoutError, FeedError) as error:
                        # Disk failures must abort, rather than masquerade as network failures.
                        if isinstance(error, OSError) and error.errno in (28, 13, 5, 30):
                            raise
                        self.event("interruption", reason=f"{type(error).__name__}: {error}")
                        self.flush()
                        if self.reconnects >= self.max_reconnects:
                            raise RuntimeError("Reconnect limit exhausted") from error
                        self.reconnects += 1
                        # Bound exponential backoff and add jitter to spread retries.
                        delay = min(60, 5 * 2 ** min(self.reconnects - 1, 4)) + random.uniform(0, 1)
                        self.event("reconnect_wait", seconds=delay)
                        self.stop.wait(min(delay, max(0, deadline - time.monotonic())))
            except Exception as error:
                error_text = f"{type(error).__name__}: {error}"
                self.event("fatal_error", reason=error_text)
                LOG.exception("Capture failed")
            finally:
                self.flush()
                self.events.flush()
                for handle in (self.raw, self.csv_file, self.events):
                    os.fsync(handle.fileno())
                # An orderly stop still fails if any pair never supplied a snapshot.
                complete_pairs = all(self.counts[f"{symbol}:snapshot"] for symbol in PAIRS)
                status = "failed" if error_text or not complete_pairs else (
                    "interrupted" if self.interrupted else "completed")
                manifest.update(ended_utc=utc_now(), elapsed_seconds=time.monotonic() - start,
                                status=status, error=error_text, messages=self.message_sequence,
                                quotes=self.sequence, counts=dict(self.counts), connections=self.connection_id,
                                reconnects=self.reconnects, invalid_quotes=self.invalid)
                write_json(self.directory / "manifest.json", manifest)
        return 1 if manifest["status"] == "failed" else 0


def main() -> int:
    """Parse capture options, install stop handlers and return the capture status."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--duration", type=float, default=600, help="Total capture seconds, including setup/retries (default 600)")
    parser.add_argument("--output", type=Path, default=Path(__file__).resolve().parent.parent / "Data")
    parser.add_argument("--max-reconnects", type=int, default=8)
    args = parser.parse_args()
    if not math.isfinite(args.duration) or args.duration <= 0 or args.max_reconnects < 0:
        parser.error("duration must be finite and positive; max-reconnects must be non-negative")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    name = time.strftime("kraken_%Y%m%dT%H%M%SZ", time.gmtime()) + "_" + uuid.uuid4().hex[:8]
    directory = args.output.resolve() / name
    directory.mkdir(parents=True, exist_ok=False)
    collector = Collector(directory, args.duration, args.max_reconnects)

    def stop(signum, frame):
        """Request a graceful stop so ``run`` can flush files and finalise metadata."""
        collector.interrupted = True
        collector.stop.set()

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    print(f"Session directory: {directory}", flush=True)
    return collector.run()


if __name__ == "__main__":
    raise SystemExit(main())
