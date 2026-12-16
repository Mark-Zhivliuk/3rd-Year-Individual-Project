# Data collector — brief explanation

The collector records **BTC/USD, ETH/BTC and ETH/USD** from Kraken's public WebSocket v2 **ticker**, using `event_trigger: "bbo"`. It records best bid/ask prices and quantities, which are the relevant inputs for the triangular-arbitrage detector. It requires no API key and does not trade.

Before recording, the program checks that all three pairs are available and online. It saves the original messages, exact decimal quotes, exchange and local receipt timestamps, local sequence numbers and connection logs. It reconnects after interruptions and requests fresh snapshots. Validation compares every CSV quote against its raw source. The exporter produces exact fixed-point binary records for future CPU/FPGA replay, rejecting rounding and overflow.

## Completed live sample

Recorded on **16 November 2026, 20:01:38–20:04:38 UTC**:

| Pair | Quotes, including initial snapshot |
| --- | ---: |
| BTC/USD | 3,376 |
| ETH/BTC | 2,068 |
| ETH/USD | 2,305 |
| **Total** | **7,749** |

The sample is in [Data/kraken_20261116T200138Z_fb0f15f2](Data/kraken_20261116T200138Z_fb0f15f2). The repository includes the quote CSV, binary schema and **7,749 binary records of 88 bytes each**. All binary records were decoded and checked against the CSV without precision loss. Nine offline tests passed. No connection interruptions or invalid quotes were logged.

**Quality finding:** 606 per-pair exchange timestamps moved backwards relative to arrival order, with a maximum backward step of 7.814627 seconds. Their cause is not established. The original local validation flagged them; use local sequence order and monotonic receipt-time differences for replay, and investigate timestamp semantics before using exchange timestamps for event-time analysis.

## Collect more data

```sh
conda activate elec0036
cd Collector/88-byte/Code  # From the repository root
python collect_kraken.py --duration 3600
```

Then validate and export the session directory printed by the collector:

```sh
python prepare_replay.py '../Data/SESSION_NAME' --export
```

All Python programs are in [Code](Code). Installation, file formats, tests and the binary interface are documented in [Code/README.md](Code/README.md).

This is a short pipeline verification sample; collect several longer sessions for research. The feed records current data, not historical quotes from the report's week. BBO events do not capture every quantity-only change or full order-book depth. Receipt timing includes network and software effects and must be measured separately from FPGA detector latency. Reset detector state at connection boundaries and wait for all three snapshots. Fees and liquidity constraints belong in the subsequent detector evaluation.

API details follow Kraken's official [ticker](https://docs.kraken.com/exchange/api-reference/spot-websocket-v2/ticker) and [instrument](https://docs.kraken.com/exchange/api-reference/spot-websocket-v2/instrument) documentation, checked on 16 November 2026.
