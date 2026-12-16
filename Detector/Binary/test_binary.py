"""Offline wire-format, liquidity, fee and replay checks for the binary detector."""
import csv
from dataclasses import replace
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "CSV"))
sys.path.insert(0, str(HERE.parents[1] / "Collector" / "88-byte" / "Code"))
from detector_fixtures import FORWARD, REVERSE, book
from market_data import FIELDS
from prepare_replay import export

DECISION = struct.Struct("<QIHH")


class BinaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        build = tempfile.TemporaryDirectory()
        cls.addClassCleanup(build.cleanup)
        cls.exe = Path(build.name) / "detector_binary"
        subprocess.run(["make", "-s", "compile-binary", f"OUTPUT={cls.exe}"],
                       cwd=HERE.parents[1], check=True)

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.folder = Path(work.name)
        self.input = self.folder / "quotes.bin"
        self.output = self.folder / "decisions.bin"

    def encode(self, quotes, *, scale=8, bad_sequence=False):
        with (self.folder / "quotes.csv").open("w", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=list[str](FIELDS))
            writer.writeheader()
            for i, q in enumerate(quotes, 1):
                writer.writerow(dict(sequence=i+int(bad_sequence and i == len(quotes)),
                                     message_sequence=i, connection_id=q.connection, symbol=q.symbol,
                                     type=q.kind, receive_utc_ns=i*10, receive_monotonic_ns=i*10,
                                     bid=q.bid, ask=q.ask, bid_qty=q.bid_qty, ask_qty=q.ask_qty))
        export(self.folder, scale, scale)

    def run_detector(self, *fees: str, output=None, success=True):
        args: list[str | Path] = [self.exe]
        if output is not None:
            args.extend(["-o", output])
        proc = subprocess.run([*args, self.input, *fees], cwd=self.folder, capture_output=True)
        self.assertEqual(proc.returncode == 0, success, proc.stderr)
        self.assertEqual(proc.stdout, b"")
        self.assertFalse((self.folder / "edge_windows.csv").exists())
        self.assertFalse((self.folder / "signals.csv").exists())
        if success:
            return list(DECISION.iter_unpack((output or self.output).read_bytes()))
        return []

    def test_little_endian_layout_and_both_directions(self):
        q = [replace(x, connection=0x01020304) for x in book(FORWARD)]
        r = [replace(x, connection=7) for x in book(REVERSE)]
        self.encode(q + r)
        self.assertEqual(self.run_detector("0"), [(3, 0x01020304, 2, 0), (6, 7, 0, 2)])
        self.assertEqual(self.output.read_bytes(), bytes.fromhex(
            "0300000000000000 04030201 0200 0000 0600000000000000 07000000 0000 0200"))

    def test_replenishment_and_no_duplicate(self):
        q = book(FORWARD, sizes=("1", "0.02", "0.035"))
        q.extend(replace(book(FORWARD, sizes=("1", v, "1"))[1], kind="update")
                 for v in ("0.02", "0.03", "0.03", "0.05", "0.06"))
        self.encode(q)
        self.assertEqual(self.run_detector("0"), [(i, 1, c, 0)
                         for i, c in enumerate([2, 1, 2, 1, 2, 1], start=3)])

    def test_reconnect_waits_for_every_snapshot(self):
        q = book(REVERSE)
        a, b, c = [replace(x, connection=2) for x in q]
        self.encode(q + [b, c, replace(b, kind="update"), a, replace(a, kind="update")])
        self.assertEqual(self.run_detector("0"), [(3, 1, 0, 2), (7, 2, 0, 2), (8, 2, 0, 1)])

    def test_parity_and_positive_edge_below_csv_precision(self):
        q = book(FORWARD, eth="500")
        self.encode(q + [replace(book(FORWARD, eth="500.00000001")[2], kind="update")])
        self.assertEqual(self.run_detector("0"), [(3, 1, 0, 0), (4, 1, 2, 0)])
        self.assertEqual(self.run_detector("0.1"), [(3, 1, 0, 0), (4, 1, 1, 0)])

    def test_fee_arguments_rescaling_and_custom_output(self):
        self.encode(book(FORWARD), scale=9)
        out = self.folder / "trial.bin"
        self.assertEqual(self.run_detector("0", "0", "0", output=out), [(3, 1, 2, 0)])
        self.assertEqual(self.run_detector("0", "3", "0"), [(3, 1, 1, 0)])
        self.assertEqual(self.run_detector(), [(3, 1, 1, 0)])
        self.run_detector("0", "0", success=False)

    def test_default_input_from_other_working_directories(self):
        self.encode(book(FORWARD))
        project = self.folder / "example project"
        installed = project / "Detector" / "Binary" / "detector_binary"
        installed.parent.mkdir(parents=True)
        shutil.copy2(self.exe, installed)
        data = project / "Collector" / "88-byte" / "Data" / "kraken_20261203T121614Z_f6253a8d"
        data.mkdir(parents=True)
        for filename in ("quotes.bin", "binary_schema.json"):
            shutil.copyfile(self.folder / filename, data / filename)
        for cwd in (project, project / "Detector", installed.parent, self.folder):
            with self.subTest(cwd=cwd):
                run = subprocess.run([installed, "-o", self.output, "0"], cwd=cwd,
                                     capture_output=True, check=True)
                self.assertEqual(run.stdout, b"")
                self.assertEqual(self.output.read_bytes(), DECISION.pack(3, 1, 2, 0))
                self.assertIn(b"Total profitable fills after fees: 1", run.stderr)

    def test_partial_book_emits_no_decisions(self):
        self.encode(book(FORWARD)[:2])
        self.assertEqual(self.run_detector("0"), [])

    def test_invalid_sequence_preserves_last_good_output(self):
        q = book(REVERSE)
        self.encode(q + [q[2]], bad_sequence=True)
        self.output.write_bytes(b"prior result")
        self.run_detector("0", success=False)
        self.assertEqual(self.output.read_bytes(), b"prior result")
        self.assertEqual(list(self.folder.glob("*.tmp.*")), [])

    def test_corrupt_input_and_input_as_output(self):
        self.encode(book(FORWARD))
        before = self.input.read_bytes()
        self.run_detector("0", output=self.input, success=False)
        self.assertEqual(self.input.read_bytes(), before)
        self.input.write_bytes(before[:-1])
        self.run_detector("0", success=False)
        self.assertFalse(self.output.exists())

    def test_missing_output_folder_is_reported(self):
        self.encode(book(FORWARD))
        self.run_detector("0", output=self.folder / "missing" / "result.bin", success=False)
        self.assertFalse(self.output.exists())


if __name__ == "__main__":
    unittest.main()
