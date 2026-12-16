"""Offline diagnostic for the two ELEC0036 captures. Run with python3 -B refill_audit.py.
Only temporary builds change. No market connection or order submission.
"""
import csv
import hashlib
import json
import os
import re
import struct
import subprocess
import sys
import tempfile
import zipfile
from collections import Counter
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CPP = ROOT / "Detector" / "CSV"
DATA = ROOT / "Collector" / "88-byte" / "Data"
sys.path.insert(0, str(CPP))
from detector_fixtures import FORWARD, REVERSE, book
from test_detector import DetectorReplayTests

CAPTURES = ("kraken_20261116T200138Z_fb0f15f2", "kraken_20261203T121614Z_f6253a8d")
FEES = ("0", "0.005", "0.01", "0.1", "0.26", "0.8")
RECORD = struct.Struct("<QQQQQIIIIQQQQ")
SCALE = 100_000_000


def build(directory, repeat):
    # Compare the shipped detector to the frozen pre-fix source without editing either.
    binary = directory / ("recheck" if repeat else "original")
    if repeat:
        subprocess.run(["make", "-s", "compile-csv", f"OUTPUT={binary}"], cwd=ROOT, check=True)
        return binary
    with zipfile.ZipFile(CPP.parent / "Original" / "one-fill-baseline.zip") as archive:
        source = archive.read("detector.cpp")
    if hashlib.sha256(source).hexdigest() != "e644a9db883b2a159276541131fc79e7117d889f625d8f2b33d1041773c8f576":
        raise RuntimeError("Unexpected source for the one-fill baseline")
    path = binary.with_suffix(".cpp")
    path.write_bytes(source)
    shared = CPP.parent / "Shared"
    subprocess.run([os.environ.get("CXX", "c++"), "-std=c++17", "-O2", "-Wall", "-Wextra",
                    "-I", shared, path, shared / "replay_schema.cpp", "-o", binary], check=True)
    return binary


def examples(binary, repeat):
    # The three legs can cover 0.04 ETH, 0.02 ETH and 0.035 ETH respectively.
    # Only the cross refreshes. The last refill is capped by the residual USD leg.
    test = DetectorReplayTests()
    test.detector = binary
    for route in (FORWARD, REVERSE):
        q = book(route, sizes=("0.002", "0.02", "0.035"))
        updates = [book(route, sizes=("1", size, "1"))[1]
                   for size in ("0.02", "0.03", "0.03", "0.05", "0.06")]
        stream = q + [replace(x, kind="update") for x in updates]
        rows, windows = test.synthetic_replay(stream)
        expected = [3, 5, 7] if repeat else [3]
        test.assert_fills(rows, route, range(3, 9), expected)
        test.assertEqual(len(windows), 1)
        actual = [Decimal(r["eth_to_trade"]) for r in rows if r["detail"] == "gross_profit_usd"]
        test.assertEqual(actual, [Decimal(s) for s in ("0.02", "0.01", "0.005")][:len(expected)])
        print(binary.name, route, "ETH", [str(x) for x in actual])
        # An identical best quote cannot reveal a silent order replacement.
        rows, _ = test.synthetic_replay(q + [replace(q[1], kind="update")] * 4)
        test.assert_fills(rows, route, range(3, 8), [3])
        # A sub-minimum increase must wait. If it grows enough, use only the delta.
        small = [replace(book(route, sizes=("1", n, "1"))[1], kind="update")
                 for n in ("0.021", "0.022")]
        rows, _ = test.synthetic_replay(q + small)
        test.assert_fills(rows, route, range(3, 6), [3, 5] if repeat else [3])
        if repeat:
            test.assertEqual([r["eth_to_trade"] for r in rows if r["detail"] == "gross_profit_usd"],
                             ["0.02000000", "0.00200000"])
        rows, _ = test.synthetic_replay(stream, fees=("1", "1", "1"))
        test.assert_fills(rows, route, range(3, 9), [])


def run(binary, capture, fee):
    output = binary.parent / "signals.csv"
    with output.open("wb") as dest:
        run = subprocess.run([binary, capture / "quotes.bin", fee], cwd=binary.parent,
                             stdout=dest, stderr=subprocess.PIPE, text=True, check=True)
    count_match = re.search(r"Total profitable fills after fees: (\d+)", run.stderr)
    net_match = re.search(r"Total net profit after fees: \$([0-9.]+)", run.stderr)
    if count_match is None or net_match is None:
        raise ValueError("Missing detector totals")
    count = int(count_match[1])
    net = net_match[1]
    fills = {}
    with output.open() as source:
        header = next(source).strip().split(",")
        for r in csv.DictReader((s for s in source if ",gross_profit_usd," in s), fieldnames=header):
            fills[int(r["sequence"])] = (r["direction"], int(Decimal(r["btc_to_trade"]) * SCALE),
                                         int(Decimal(r["eth_to_trade"]) * SCALE))
    if len(fills) != count:
        raise ValueError("Missing or duplicate fill sequence")
    return fills, net


def side(record, route):
    pair = record[6]
    bid = (pair == 2) == (route == FORWARD)
    return pair, record[9 if bid else 10], record[11 if bid else 12]


def gross_windows(records):
    """Independently test integer-tick detection, then find each gross window's end."""
    bid, ask = [0] * 3, [0] * 3
    raw_bid, raw_ask = [0] * 3, [0] * 3
    positive = {}
    ticks = (10_000_000, 100, 1_000_000)
    for rec in records:
        i = rec[6]
        raw_bid[i], raw_ask[i] = rec[9:11]
        bid[i], br = divmod(rec[9], ticks[i])
        ask[i], ar = divmod(rec[10], ticks[i])
        if br or ar:
            raise ValueError("Off-tick price in capture")
        if not all(bid):
            continue
        forward = ask[0] * ask[1] < bid[2] * 100_000
        reverse = bid[0] * bid[1] > ask[2] * 100_000
        if (forward != (raw_ask[0] * raw_ask[1] < raw_bid[2] * SCALE)
                or reverse != (raw_bid[0] * raw_bid[1] > raw_ask[2] * SCALE)):
            raise AssertionError(f"Tick comparison mismatch at {rec[0]}")
        if forward:
            positive[rec[0]] = FORWARD
        if reverse:
            positive[rec[0]] = REVERSE
    end = {}
    for seq, route in reversed(positive.items()):
        if positive.get(seq + 1) == route:
            end[seq] = end[seq + 1]
        elif seq < len(records):
            end[seq] = records[seq][3]  # zero-based index of first non-positive update
        else:
            raise ValueError("Right-censored gross window")
    print("positive decisions by tick product", dict(Counter(positive.values())))
    return end


def analyse(records, fills, delay=False):
    """Check conservation independently, classify repeat triggers and time fixed-size validity."""
    if not fills:
        return Counter(), []
    # These two captures have one connection, 1e8 scales, and no overlapping directions.
    levels = {route: [(0, 0, 0)] * 3 for route in (FORWARD, REVERSE)}
    seen = set()
    triggers = Counter()
    lifetimes = []
    for rec in records:
        seq = rec[0]
        for route, legs in levels.items():
            i, price, qty = side(rec, route)
            old, shown, consumed = legs[i]
            legs[i] = (price, qty, min(qty, consumed) if old == price else 0)
            via = legs[0][0] * legs[1][0]
            direct = legs[2][0] * SCALE
            positive = direct > via if route == FORWARD else via > direct
            if not positive:
                seen.discard(route)
            if seq not in fills or fills[seq][0] != route:
                continue
            if not positive:
                raise AssertionError(f"Non-positive fill at {seq}")
            if route in seen:
                triggers["repriced" if price != old else "increased" if qty > shown else "other"] += 1
            seen.add(route)
            _, btc, eth = fills[seq]
            sizes = (btc, eth, eth)
            if delay:
                # Freeze pre-fill debits, delay just this decision. An adverse quantity
                # or ANY route-side price change ends uninterrupted support.
                for j in range(seq, len(records)):
                    later = records[j]
                    k, p, q = side(later, route)
                    if p != legs[k][0] or q < legs[k][2] + sizes[k]:
                        lifetimes.append(later[3] - rec[3])
                        break
                else:
                    raise ValueError("Right-censored signal. Handle before reporting lifetimes.")
            for k, (p, display, used) in enumerate(legs):
                if used + sizes[k] > display:
                    raise AssertionError(f"Overdraw at {seq}, leg {k}")
                legs[k] = (p, display, used + sizes[k])
    return triggers, lifetimes


def main():
    with tempfile.TemporaryDirectory() as folder:
        original, recheck = [build(Path(folder), flag) for flag in (False, True)]
        examples(original, False)
        examples(recheck, True)
        for name in CAPTURES:
            capture = DATA / name
            print("\n", name)
            schema = json.loads((capture / "binary_schema.json").read_text())
            if schema["price_scale"] != SCALE or schema["quantity_scale"] != SCALE:
                raise ValueError("Audit expects 1e8 prices and sizes")
            records = list(RECORD.iter_unpack((capture / "quotes.bin").read_bytes()))
            if any(r[5] != 1 or r[0] != n or (n > 1 and r[3] < records[n-2][3])
                   for n, r in enumerate(records, 1)):
                raise ValueError("Expected one ordered session")
            print("minimum consecutive gap (ns)", min(b[3] - a[3] for a, b in zip(records, records[1:])))
            end = gross_windows(records)
            print("fee_pct base_fills base_net recheck_fills recheck_net repeat_triggers")
            for fee in FEES:
                base, net = run(original, capture, fee)
                alt, alt_net = run(recheck, capture, fee)
                old, _ = analyse(records, base)
                if old:
                    raise AssertionError("Unexpected baseline")
                triggers, times = analyse(records, alt, delay=True)
                print(fee, len(base), net, len(alt), alt_net, dict(triggers))
                if times:
                    gross = [end[s] - records[s-1][3] for s in alt]
                    if any(x > y for x, y in zip(times, gross, strict=True)):
                        raise AssertionError("Unchanged prices cannot outlast a gross window")
                    print("  delay_us: (current gross edge survives, same prices and sufficient size)",
                          {d: (sum(t > d * 1000 for t in gross), sum(t > d * 1000 for t in times))
                           for d in (1, 10, 50, 100, 500, 1000, 10000, 100000)})
                    print("  baseline-only sequences", len(base.keys() - alt.keys()),
                          "recheck-only sequences", len(alt.keys() - base.keys()))
                if name == CAPTURES[1] and fee in ("0", "0.005"):
                    for seq in (52164, 52167):
                        print("  sequence", seq, "original", base.get(seq), "recheck", alt.get(seq))


if __name__ == "__main__":
    main()
