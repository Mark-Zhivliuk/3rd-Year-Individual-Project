"""Run with python -B test_detector.py -v. All generated files live in a temporary directory."""
import hashlib
import json
import csv
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
COLLECTOR = HERE.parents[1] / "Collector" / "88-byte"
sys.path.insert(0, str(COLLECTOR / "Code"))
from prepare_replay import export
from market_data import FIELDS
from detector_fixtures import FORWARD, REVERSE, SIDES, SYMBOLS, USD_ATOM, ZERO_FEES, book, cash_flows

NOVEMBER = COLLECTOR / "Data" / "kraken_20261116T200138Z_fb0f15f2"
DECEMBER = COLLECTOR / "Data" / "kraken_20261203T121614Z_f6253a8d" / "quotes.bin"


class DetectorReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temporary.cleanup)
        root = Path(temporary.name)
        cls.run_dir = root / "replay"
        cls.run_dir.mkdir()
        cls.detector = root / "detector"
        subprocess.run(["make", "-s", "compile-csv", f"OUTPUT={cls.detector}"],
                       cwd=HERE.parents[1], check=True)

    def november_export(self, destination, price_decimals, quantity_decimals=8):
        destination.mkdir()
        shutil.copyfile(NOVEMBER / "quotes.csv", destination / "quotes.csv")
        export(destination, price_decimals, quantity_decimals)
        return destination / "quotes.bin"

    def replay(self, quotes, fee="0", check=True):
        return subprocess.run([self.detector, quotes, fee], cwd=self.run_dir,
                              capture_output=True, check=check)

    def test_november_price_scale(self):
        original = self.replay(NOVEMBER / "quotes.bin")
        self.assertIn(b"Total profitable fills after fees: 97\n", original.stderr)
        windows = self.run_dir / "edge_windows.csv"
        expected_windows = windows.read_bytes()
        for price, quantity in [(7, 8), (10, 9)]:
            with self.subTest(price=price, quantity=quantity), tempfile.TemporaryDirectory() as tmp:
                quotes = self.november_export(Path(tmp) / "alternate", price, quantity)
                result = self.replay(quotes)
                self.assertTrue(original.stdout == result.stdout, "signal CSV differs")
                # The first diagnostic line names the input path.
                self.assertEqual(original.stderr.splitlines()[1:], result.stderr.splitlines()[1:])
                self.assertTrue(expected_windows == windows.read_bytes(), "edge windows differ")

    def test_missing_and_mismatched_schema(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "alternate"
            quotes = self.november_export(folder, 7)
            schema = folder / "binary_schema.json"
            schema.unlink()
            self.assert_schema_error(quotes, b"cannot open")
            shutil.copyfile(NOVEMBER / "binary_schema.json", schema)
            self.assert_schema_error(quotes, b"binary_sha256 mismatch")

    def assert_schema_error(self, quotes, reason):
        result = self.replay(quotes, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, b"")
        self.assertIn(reason, result.stderr)

    def test_unrepresentable_prices(self):
        # Both inputs fit the source format, but not the internal eight-decimal uint64.
        cases = [(9, "1.000000001", "1.000000002"),
                 (0, "184467440738", "184467440739")]
        for decimals, bid, ask in cases:
            with self.subTest(decimals=decimals), tempfile.TemporaryDirectory() as tmp:
                folder = Path(tmp)
                with (NOVEMBER / "quotes.csv").open(newline="") as source:
                    row = next(csv.DictReader(source))
                row.update(bid=bid, ask=ask)
                with (folder / "quotes.csv").open("w", newline="") as target:
                    writer = csv.DictWriter(target, fieldnames=list(row))
                    writer.writeheader()
                    writer.writerow(row)
                export(folder, decimals, 8)
                result = self.replay(folder / "quotes.bin", check=False)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(b"cannot be represented exactly at 1e-8 at record 1", result.stderr)


    def synthetic_replay(self, quotes, fees=ZERO_FEES):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            with (folder / "quotes.csv").open("w", newline="") as target:
                writer = csv.DictWriter(target, fieldnames=list[str](FIELDS))
                writer.writeheader()
                for seq, q in enumerate(quotes, 1):
                    writer.writerow(dict(sequence=seq, message_sequence=seq, connection_id=q.connection,
                                         symbol=q.symbol, type=q.kind, receive_utc_ns=seq * 1_000_000,
                                         receive_monotonic_ns=seq * 1_000_000, bid=q.bid, ask=q.ask,
                                         bid_qty=q.bid_qty, ask_qty=q.ask_qty))
            export(folder, 8, 8)
            result = subprocess.run([self.detector, folder / "quotes.bin", *fees], cwd=folder,
                                    capture_output=True, text=True, check=True)
            rows = list(csv.DictReader(result.stdout.splitlines()))
            with (folder / "edge_windows.csv").open(newline="") as source:
                windows = list(csv.DictReader(source))
            return rows, windows

    def assert_fills(self, rows, route, evaluated, fills):
        # Check every decision, including all zero signals in the opposite direction.
        expected = [(seq, direction, int(direction == route and seq in fills))
                    for seq in evaluated for direction in (FORWARD, REVERSE)]
        decisions = [(int(r["sequence"]), r["direction"], int(r["signal"]))
                     for r in rows if not r["detail"]]
        self.assertEqual(decisions, expected)
        for detail in ("gross_profit_usd", "limiting_order"):
            self.assertEqual([(int(r["sequence"]), r["direction"]) for r in rows
                              if r["detail"] == detail], [(seq, route) for seq in fills])

    def assert_trade(self, rows, seq, route, quotes, btc, eth, limits, fees=ZERO_FEES):
        btc, eth = Decimal(btc), Decimal(eth)
        info = {r["detail"]: r for r in rows if r["sequence"] == str(seq)
                and r["direction"] == route and r["detail"]}
        trade = info["gross_profit_usd"]
        self.assertEqual((Decimal(trade["btc_to_trade"]), Decimal(trade["eth_to_trade"])), (btc, eth))
        self.assertEqual(trade["meets_minimums"], "1")
        self.assertEqual(info["limiting_order"]["value"].split("|"), limits)
        for field, expected in cash_flows(route, quotes, btc, eth, fees).items():
            # CSV monetary columns print ten decimals. Exact fee cliffs are tested via signals.
            self.assertLessEqual(abs(Decimal(trade[field]) - expected), Decimal("0.00000000005"),
                                 f"{route} at quote {seq}: {field}")

    def test_both_routes_at_parity_and_one_tick_either_side(self):
        # Buying/selling through BTC costs/returns exactly 500 USD per ETH.
        for route in (FORWARD, REVERSE):
            for direct in ("499.99", "500", "500.01"):
                with self.subTest(route=route, direct=direct):
                    quotes = book(route, eth=direct, sizes=("1", "1", "0.1"))
                    rows, _ = self.synthetic_replay(quotes)
                    price = Decimal(direct)
                    cost, proceeds = (Decimal(500), price) if route == FORWARD else (price, Decimal(500))
                    edge_bps = (proceeds - cost) * 10000 / cost
                    edge = next(r for r in rows if r["direction"] == route and not r["detail"])
                    self.assertLessEqual(abs(Decimal(edge["gross_edge_bps"]) - edge_bps),
                                         Decimal("0.0000005"))
                    fills = [3] if proceeds > cost else []
                    self.assert_fills(rows, route, [3], fills)
                    if fills:
                        self.assert_trade(rows, 3, route, quotes, "0.005", "0.1",
                                          ["ETH/USD " + SIDES[route][2]])

    def test_liquidity_limits_each_leg_and_three_way_tie(self):
        for route in (FORWARD, REVERSE):
            labels = [f"{symbol} {side}" for symbol, side in zip(SYMBOLS, SIDES[route])]
            for sizes, btc, eth, limits in [
                (("0.01", "1", "1"), "0.01", "0.2", labels[:1]),
                (("1", "0.03", "1"), "0.0015", "0.03", labels[1:2]),
                (("1", "1", "0.04"), "0.002", "0.04", labels[2:]),
                (("0.005", "0.1", "0.1"), "0.005", "0.1", labels),
            ]:
                with self.subTest(route=route, sizes=sizes):
                    quotes = book(route, sizes=sizes)
                    rows, _ = self.synthetic_replay(quotes)
                    self.assert_fills(rows, route, [3], [3])
                    self.assert_trade(rows, 3, route, quotes, btc, eth, limits)

    def test_btc_lot_rounding_and_asymmetric_fees(self):
        fees = ("0.01", "0.02", "0.03")
        # The cross leg transfers 0.0001000005 BTC. Buy the ceiling or sell the floor.
        for route, btc in [(FORWARD, "0.00010001"), (REVERSE, "0.00010000")]:
            with self.subTest(route=route):
                quotes = book(route, sizes=("1", "0.00200001", "1"))
                rows, _ = self.synthetic_replay(quotes, fees)
                self.assert_fills(rows, route, [3], [3])
                self.assert_trade(rows, 3, route, quotes, btc, "0.00200001",
                                  ["ETH/BTC " + SIDES[route][1]], fees)

    def test_individual_fee_ceiling_and_strict_break_even(self):
        # Synthetic eight-decimal prices exercise v1 arithmetic at finer precision
        # than Kraken's USD price ticks. Direct and implied ETH/USD differ by 0.00120003.
        fees = ("0.0001", "0.0002", "0.0001")
        for size, net_atoms in [("0.01000010", -1), ("0.01000001", 0), ("0.015", 1)]:
            with self.subTest(size=size):
                quotes = book(FORWARD, btc="300.00719999", cross="1", eth="300.00840002",
                              sizes=("1", "1", size))
                economics = cash_flows(FORWARD, quotes, Decimal(size), Decimal(size), fees)
                self.assertEqual(economics["net_profit_usd"], net_atoms * USD_ATOM)
                rows, _ = self.synthetic_replay(quotes, fees)
                self.assert_fills(rows, FORWARD, [3], [3] if net_atoms > 0 else [])
                if net_atoms > 0:
                    self.assert_trade(rows, 3, FORWARD, quotes, size, size, ["ETH/USD bid"], fees)

    def test_minimum_base_order_quantities(self):
        # Each passing trade meets the other base minimum and all three cost minimums.
        for route in (FORWARD, REVERSE):
            for cross, direct, btc_min, eth_min, target in [
                ("0.01", "110" if route == FORWARD else "95", "0.00006000", "0.006", "BTC"),
                ("0.05", "510" if route == FORWARD else "490", "0.00010000", "0.002", "ETH"),
            ]:
                for at_min in (False, True):
                    with self.subTest(route=route, minimum=target, at_min=at_min):
                        side = 0 if target == "BTC" else 2
                        size = Decimal(btc_min if target == "BTC" else eth_min)
                        sizes = [Decimal(1)] * 3
                        sizes[side] = size if at_min else size - Decimal("0.00000001")
                        quotes = book(route, cross=cross, eth=direct, sizes=sizes)
                        rows, _ = self.synthetic_replay(quotes)
                        self.assert_fills(rows, route, [3], [3] if at_min else [])
                        if at_min:
                            self.assert_trade(rows, 3, route, quotes, btc_min, eth_min,
                                              [SYMBOLS[side] + " " + SIDES[route][side]])

    def test_minimum_usd_notional_on_each_usd_leg(self):
        # Make the less valuable leg 0.50 USD, then lower its price by one venue tick.
        for route, btc, eth, allowed in [(FORWARD, "5000", "300", True),
                                          (FORWARD, "4999.9", "300", False),
                                          (REVERSE, "6000", "250", True),
                                          (REVERSE, "6000", "249.99", False)]:
            with self.subTest(route=route, btc=btc, eth=eth):
                quotes = book(route, btc=btc, eth=eth, sizes=("1", "1", "0.002"))
                rows, _ = self.synthetic_replay(quotes)
                self.assert_fills(rows, route, [3], [3] if allowed else [])
                if allowed:
                    self.assert_trade(rows, 3, route, quotes, "0.0001", "0.002",
                                      ["ETH/USD " + SIDES[route][2]])

    def test_same_price_refill_before_and_after_window_closes(self):
        for route in (FORWARD, REVERSE):
            with self.subTest(route=route):
                quotes = book(route, sizes=("1", "0.02", "1"))
                closed = book(route, eth="500")[2]
                deeper = book(route, sizes=("1", "0.03", "1"))[1]
                # Fill the increase immediately. After a shrink, reopening the edge
                # alone frees nothing. Another increase then makes 0.01 ETH available.
                updates = [deeper, quotes[1], closed, quotes[2], deeper, quotes[0]]
                stream = quotes + [replace(q, kind="update") for q in updates]
                rows, windows = self.synthetic_replay(stream)
                self.assert_fills(rows, route, range(3, 10), [3, 4, 8])
                self.assertEqual([w["start_sequence"] for w in windows], ["3", "7"])
                limit = ["ETH/BTC " + SIDES[route][1]]
                self.assert_trade(rows, 3, route, quotes, "0.001", "0.02", limit)
                self.assert_trade(rows, 4, route, quotes, "0.0005", "0.01", limit)
                self.assert_trade(rows, 8, route, quotes, "0.0005", "0.01", limit)

    def test_refill_of_each_leg_is_capped_by_other_legs_remaining_size(self):
        fees = ("0.01", "0.02", "0.03")
        for route in (FORWARD, REVERSE):
            for pair, initial, next_limit in [
                (0, ("0.001", "0.035", "0.04"), 1),
                (1, ("0.002", "0.02", "0.035"), 2),
                (2, ("0.00175", "0.04", "0.02"), 0),
            ]:
                with self.subTest(route=route, pair=pair):
                    quotes = book(route, sizes=initial)
                    # The first fill consumes 0.02 ETH. Replenish its bottleneck
                    # to 0.04 ETH equivalent. Only 0.015 ETH fits the next leg.
                    deeper = book(route, sizes=("0.002", "0.04", "0.04"))[pair]
                    updates = [quotes[pair], deeper, deeper, quotes[next_limit]]
                    stream = quotes + [replace(q, kind="update") for q in updates]
                    rows, windows = self.synthetic_replay(stream, fees)
                    self.assert_fills(rows, route, range(3, 8), [3, 5])
                    self.assertEqual(len(windows), 1)
                    labels = [f"{s} {side}" for s, side in zip(SYMBOLS, SIDES[route])]
                    self.assert_trade(rows, 3, route, quotes, "0.001", "0.02", [labels[pair]], fees)
                    self.assert_trade(rows, 5, route, quotes, "0.00075", "0.015",
                                      [labels[next_limit]], fees)

    def test_small_refills_accumulate_until_minimum_without_reusing_size(self):
        for route in (FORWARD, REVERSE):
            with self.subTest(route=route):
                quotes = book(route, sizes=("1", "0.02", "1"))
                updates = [replace(book(route, sizes=("1", size, "1"))[1], kind="update")
                           for size in ("0.021", "0.021", "0.022", "0.022")]
                rows, _ = self.synthetic_replay(quotes + updates)
                self.assert_fills(rows, route, range(3, 8), [3, 6])
                self.assert_trade(rows, 6, route, quotes, "0.0001", "0.002",
                                  ["ETH/BTC " + SIDES[route][1]])

    def test_repriced_liquidity_must_still_cover_fees(self):
        fees = ("0.6",) * 3
        for route, weak, strong in [(FORWARD, "508", "511"), (REVERSE, "492", "489")]:
            with self.subTest(route=route):
                sizes = ("1", "0.035", "0.02")
                quotes = book(route, sizes=sizes)
                updates = [replace(book(route, eth=p, sizes=sizes)[2], kind="update")
                           for p in (weak, strong, strong)]
                rows, windows = self.synthetic_replay(quotes + updates, fees)
                self.assert_fills(rows, route, range(3, 7), [3, 5])
                self.assertEqual(len(windows), 1)
                self.assert_trade(rows, 5, route, quotes[:2] + [updates[1]], "0.00075",
                                  "0.015", ["ETH/BTC " + SIDES[route][1]], fees)

    def test_reconnect_clears_quotes_fills_and_open_window(self):
        for route in (FORWARD, REVERSE):
            with self.subTest(route=route):
                quotes = book(route, sizes=("1", "0.02", "1"))
                btc, cross, eth = [replace(q, connection=2) for q in quotes]
                stream = quotes + [replace(quotes[2], kind="update"), eth, cross,
                                   replace(cross, kind="update"), btc, replace(btc, kind="update"),
                                   replace(eth, connection=3)]
                rows, windows = self.synthetic_replay(stream)
                self.assert_fills(rows, route, [3, 4, 8, 9], [3, 8])
                for seq in (3, 8):
                    self.assert_trade(rows, seq, route, quotes, "0.001", "0.02",
                                      ["ETH/BTC " + SIDES[route][1]])
                self.assertEqual([(w["direction"], w["start_sequence"], w["end_sequence"],
                                   w["quotes"], w["duration_ms"], w["met_min_sizes"], w["closed_by"])
                                  for w in windows],
                                 [(route, "3", "4", "2", "1.000", "1", "connection_reset"),
                                  (route, "8", "9", "2", "1.000", "1", "connection_reset")])

    def test_december_fee_runs(self):
        # Compare with the archived runs without distributing the reports.
        checks = json.loads((HERE / "fee_runs" / "checksums.json").read_text())
        for fee in ("0", "0.005", "0.01", "0.1", "0.26", "0.8"):
            with self.subTest(fee=fee):
                signals = self.run_dir / "signals.csv"
                with signals.open("wb") as output:
                    run = subprocess.run([self.detector, DECEMBER, fee], cwd=self.run_dir,
                                         stdout=output, stderr=subprocess.PIPE, check=True)
                with signals.open("rb") as stream:
                    self.assertEqual(hashlib.file_digest(stream, "sha256").hexdigest(), checks[fee]["signals"])
                lines = run.stderr.splitlines()
                self.assertEqual(lines[0], f"Reading {DECEMBER}".encode())
                summary = b"\n".join(lines[1:])
                self.assertEqual(hashlib.sha256(summary).hexdigest(), checks[fee]["summary"])


if __name__ == "__main__":
    unittest.main()
