"""Offline regression tests: precision, provenance, failures and reconnect boundaries."""
import csv
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from collect_kraken import Collector
from market_data import PAIRS, RECORD, pack_quote, quote_row, read_json, scaled_uint64, timestamp_ns
from prepare_replay import export, validate


def ticker(symbol, kind="snapshot"):
    """Build a ticker JSON message with exact decimal and nanosecond literals."""
    # Literal numeric spellings exercise exact JSON deserialisation.
    return ('{"channel":"ticker","type":"' + kind + '","data":[{"symbol":"' + symbol +
            '","bid":0.03123456,"ask":0.03123457,"bid_qty":1.12345678,'
            '"ask_qty":2.00000001,"timestamp":"2026-11-16T20:00:00.123456789Z"}]}')


def frames():
    """Return instrument metadata, ticker acknowledgements, snapshots and an update."""
    return [json.dumps({"channel": "instrument", "type": "snapshot", "data": {
        "pairs": [{"symbol": symbol, "status": "online"} for symbol in PAIRS]}})] + [
        json.dumps({"method": "subscribe", "success": True,
                    "result": {"channel": "ticker", "symbol": symbol}}) for symbol in PAIRS
    ] + [ticker(symbol) for symbol in PAIRS] + [ticker(PAIRS[0], "update")]


class FakeSocket:
    """Replace a WebSocket with scripted messages and captured outbound requests."""

    def __init__(self, collector, messages, finish=True):
        """Bind messages to a collector, choosing a clean stop or failure at EOF."""
        self.collector, self.messages, self.finish = collector, iter(messages), finish
        self.sent = []

    def __enter__(self):
        """Return this socket for the collector's connection context manager."""
        return self

    def __exit__(self, *args):
        """Leave the fake context without resource cleanup or exception suppression."""
        pass

    def send(self, value):
        """Decode and retain an outgoing JSON request for later assertions."""
        self.sent.append(json.loads(value))

    def recv(self, timeout):
        """Return the next frame, then simulate a stop or connection failure.

        ``timeout`` is accepted for compatibility with the real socket API;
        scripted messages are delivered immediately.
        """
        try:
            return next(self.messages)
        except StopIteration:
            if self.finish:
                # Match a receive timeout while letting the session loop see the stop.
                self.collector.stop.set()
                raise TimeoutError
            raise ConnectionError("simulated connection failure")


class CollectorTests(unittest.TestCase):
    """Exercise capture, validation and replay export without network access."""

    def setUp(self):
        """Create an isolated session directory and register automatic cleanup."""
        self.temp = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp.name)
        self.addCleanup(self.temp.cleanup)

    def capture(self, messages=None):
        """Run a capture with scripted frames and return its status and fake socket."""
        collector = Collector(self.directory, duration=60, max_reconnects=0)
        socket = FakeSocket(collector, messages if messages is not None else frames())
        with patch("collect_kraken.connect", return_value=socket):
            result = collector.run()
        return result, socket

    def test_roundtrip_raw_csv_binary(self):
        """Preserve exact values and snapshot flags across raw, CSV and binary output."""
        result, socket = self.capture()
        self.assertEqual(result, 0)
        self.assertTrue(validate(self.directory)["passed"])
        self.assertEqual(socket.sent[-1]["params"]["event_trigger"], "bbo")
        schema = export(self.directory, 8, 8)
        self.assertEqual(schema["records"], 4)
        binary = (self.directory / "quotes.bin").read_bytes()
        self.assertEqual(len(binary), 4 * 88)
        first = RECORD.unpack_from(binary)
        self.assertEqual(first[9:], (3123456, 3123457, 112345678, 200000001))
        self.assertEqual(first[7], 1)  # snapshot flag
        self.assertEqual(RECORD.unpack_from(binary, 3 * 88)[7], 0)
        with self.assertRaises(FileExistsError):
            export(self.directory, 8, 8)

    def test_csv_corruption_detected(self):
        """Fail validation when a CSV price differs from the saved raw message."""
        self.capture()
        path = self.directory / "quotes.csv"
        path.write_text(path.read_text().replace("0.03123456", "0.03123455", 1))
        self.assertFalse(validate(self.directory)["passed"])

    def test_truncated_raw_detected(self):
        """Fail validation when the raw message file ends with incomplete JSON."""
        self.capture()
        path = self.directory / "raw.jsonl"
        path.write_text(path.read_text()[:-10])
        self.assertFalse(validate(self.directory)["passed"])

    def test_subscription_rejection_fails(self):
        """Mark the capture as failed when the exchange rejects a subscription."""
        result, _ = self.capture([json.dumps({"method": "subscribe", "success": False, "error": "bad pair"})])
        self.assertEqual(result, 1)
        self.assertEqual(json.loads((self.directory / "manifest.json").read_text())["status"], "failed")

    def test_reconnect_requires_fresh_snapshots(self):
        """Accept fresh snapshots after a retry and retain the connection boundary."""
        collector = Collector(self.directory, 60, 1)
        first = FakeSocket(collector, frames(), finish=False)
        second = FakeSocket(collector, frames())
        with patch("collect_kraken.connect", side_effect=[first, second]), \
             patch.object(collector.stop, "wait", return_value=False):
            self.assertEqual(collector.run(), 0)
        report = validate(self.directory)
        self.assertTrue(report["passed"])
        self.assertEqual(report["connection_interruptions"], 1)
        with (self.directory / "quotes.csv").open() as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual([row["connection_id"] for row in rows], ["1"] * 4 + ["2"] * 4)

    def test_update_before_snapshot_rejected(self):
        """Reject an update that arrives before its pair's connection-local snapshot."""
        result, _ = self.capture(frames()[:4] + [ticker(PAIRS[0], "update")])
        self.assertEqual(result, 1)
        manifest = json.loads((self.directory / "manifest.json").read_text())
        self.assertEqual(manifest["invalid_quotes"], 1)

    def test_no_silent_precision_loss(self):
        """Reject inexact, overflowing and non-positive fixed-point conversions."""
        self.assertEqual(scaled_uint64("0.00000001", 8), 1)
        for value in ("0.000000001", "184467440737.09551616", "NaN", "-1", "0"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                scaled_uint64(value, 8)

    def test_nanosecond_timestamp(self):
        """Retain nine fractional timestamp digits and reject excess precision."""
        self.assertEqual(timestamp_ns("1970-01-01T00:00:00.000000001Z"), 1)
        self.assertEqual(timestamp_ns("2026-11-16T20:00:00.123456789Z") % 10**9, 123456789)
        with self.assertRaises(ValueError):
            timestamp_ns("2026-11-16T20:00:00.1234567891Z")

    def test_invalid_quote_and_missing_timestamp(self):
        """Encode missing exchange time as zero and reject locked bid/ask prices."""
        data = read_json(ticker(PAIRS[0]))["data"][0]
        envelope = dict(message_sequence=1, connection_id=1, receive_utc_ns=1, receive_monotonic_ns=1)
        del data["timestamp"]
        row = quote_row(data, "snapshot", 1, envelope)
        self.assertEqual(RECORD.unpack(pack_quote(row))[4], 0)
        data["bid"] = data["ask"]
        with self.assertRaises(ValueError):
            quote_row(data, "snapshot", 1, envelope)


if __name__ == "__main__":
    unittest.main()
