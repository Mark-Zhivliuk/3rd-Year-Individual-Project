"""Offline checks for the fee replays behind Figure 14."""
import csv
from dataclasses import replace
from io import StringIO
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "Collector" / "88-byte" / "Code"))
sys.path.insert(0, str(HERE.parent / "Detector" / "CSV"))
from detector_fixtures import FORWARD, REVERSE, book
from market_data import FIELDS
from prepare_replay import export


class FeeCurveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        work = tempfile.TemporaryDirectory()
        cls.addClassCleanup(work.cleanup)
        cls.exe = Path(work.name) / "fee_sweep"
        subprocess.run(["make", "-s", "compile-fees", f"OUTPUT={cls.exe}"],
                       cwd=HERE.parent, check=True)

    def replay(self, quotes, *percentages):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            with (folder / "quotes.csv").open("w", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=list[str](FIELDS))
                writer.writeheader()
                for i, q in enumerate(quotes, 1):
                    writer.writerow(dict(sequence=i, message_sequence=i, connection_id=q.connection,
                                         symbol=q.symbol, type=q.kind, receive_utc_ns=i*10,
                                         receive_monotonic_ns=i*10, bid=q.bid, ask=q.ask,
                                         bid_qty=q.bid_qty, ask_qty=q.ask_qty))
            export(folder, 8, 8)
            result = subprocess.run([self.exe, folder / "quotes.bin"], cwd=folder, check=True,
                                    input="\n".join(percentages), text=True, capture_output=True)
            return list(csv.DictReader(StringIO(result.stdout)))

    def test_three_fees_in_both_directions(self):
        quotes = book(FORWARD) + [replace(q, connection=2) for q in book(REVERSE)]
        row, = self.replay(quotes, "0.1")
        self.assertEqual((row["fee_ppm"], row["fills"]), ("1000", "2"))
        # Forward notionals are $500, $500 and $510. Reverse uses $500, $500 and $490.
        self.assertAlmostEqual(float(row["gross_usd"]), 20)
        self.assertAlmostEqual(float(row["fees_usd"]), 3)
        self.assertAlmostEqual(float(row["net_usd"]), 17)
        self.assertAlmostEqual(float(row["forward_net_usd"]), 8.49)
        self.assertAlmostEqual(float(row["reverse_net_usd"]), 8.51)

    def test_skipped_fill_preserves_liquidity_and_each_rate_starts_fresh(self):
        quotes = book(FORWARD, eth="500.01")
        quotes.append(replace(book(FORWARD, eth="510")[2], kind="update"))
        zero, higher, blocked, again = self.replay(quotes, "0", "0.1", "0.8", "0")
        self.assertEqual(zero, again)
        # At zero fees the first fill consumes the ETH/BTC size. A fee of 0.1%
        # skips that fill and leaves the size available for the better bid.
        self.assertAlmostEqual(float(zero["net_usd"]), 0.01)
        self.assertAlmostEqual(float(higher["net_usd"]), 8.49)
        self.assertEqual(blocked["fills"], "0")
        for key in ("gross_usd", "fees_usd", "net_usd"):
            self.assertEqual(float(blocked[key]), 0)

    def test_replenishment_and_partial_size(self):
        quotes = book(FORWARD, sizes=("1", "0.02", "0.035"))
        quotes.extend(replace(book(FORWARD, sizes=("1", size, "1"))[1], kind="update")
                      for size in ("0.02", "0.03", "0.03", "0.05", "0.06"))
        row, = self.replay(quotes, "0.005")
        self.assertEqual((row["fee_ppm"], row["fills"]), ("50", "3"))
        self.assertAlmostEqual(float(row["gross_usd"]), 0.035 * 10)
        self.assertAlmostEqual(float(row["fees_usd"]), 0.035 * 1510 * 0.00005)


if __name__ == "__main__":
    unittest.main()
