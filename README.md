# 3rd-Year-Individual-Project

FPGA-Accelerated Triangular Arbitrage Detection in Cryptocurrency Markets: A Latency Comparison with CPU Processing.

## ELEC0036 · Triangular arbitrage on CPU and FPGA

The project records Kraken quotes, replays them through C++ detectors and compares CPU latency and output formats. The two sample recordings support offline tests and replays. Reports, raw feed logs and generated charts stay local. The CSV regression test checks SHA-256 hashes of the six reference runs.

### Quick start

From the repository root, use a C++17 compiler, Make and Conda. Skip the environment creation step if you already have `elec0036`.

```sh
(cd Collector/88-byte/Code && conda env create -f environment.yml)
conda activate elec0036
make build
make test
make binary RECORDING=B FEE=0
```

Open [ELEC0036.code-workspace](ELEC0036.code-workspace) in Visual Studio Code or open this project root. The C++ detectors use the project [Makefile](Makefile) and Xcode's compiler. The Python tasks use the `elec0036` Conda environment at `~/miniconda3/envs/elec0036/bin/python`. If VS Code remembers another interpreter, choose **Python: Select Interpreter** once for this workspace.

## Choose a path

| Folder | Purpose |
|---|---|
| [Collector/88-byte](Collector/88-byte/Code/README.md) | Record Kraken quotes, validate the feed and generate 88-byte `quotes.bin` inputs. Both replay inputs are in [Data](Collector/88-byte/Data). |
| [Detector/Original](Detector/Original/detector_original.cpp) | Historical baseline. It allows one simulated fill during an uninterrupted positive edge, then resets after the edge closes. The [source archive](Detector/Original/one-fill-baseline.zip) contains only the frozen detector.cpp used by the audit. |
| [Detector/CSV](Detector/CSV/detector_csv.cpp) | Current logic with replenishment. Writes the detailed signal, cash-flow and window reports. |
| [Detector/Binary](Detector/Binary/README.md) | Current logic with the same 88-byte input. Writes one 16-byte decision per eligible quote. |
| [Detector/Shared](Detector/Shared/detector.cpp) | Common pricing, size, lot rounding, fees and liquidity accounting for CSV and binary. |
| [Detector analysis](Detector%20analysis/README.md) | Replays, fee analysis, binary comparison, CPU timings, 14 figures and the [refill audit](Detector%20analysis/Review/refill_audit.py). |

Only the **88-byte input** is implemented. The empty `40-byte` and `16-byte` folders are available for future quote formats. The working 16-byte record describes the **output** of the binary detector.

## Run in VS Code

**⌘⇧B** runs the binary detector on recording A with the original 0.8% fee on each leg. For the zero-fee run or another detector, open **Terminal → Run Task**. Choose **Analysis · check binary vs CSV at six fees** to verify decisions, or **Analysis · remeasure CPU and refresh charts** to run the benchmark. Code Runner’s **Run Code** uses the active source file. Open a numbered analysis script and press **⌃⌥N** to draw just that chart.

In the full workspace or the `Detector` folder, **Run Code** (⌃⌥N) on a binary or CSV source file or its header runs the corresponding Make target. The `Detector/Binary` and `Detector/CSV` folders also have their own settings if opened separately. Use **Run Code** or **⌘⇧B** for these programs. The C++ extension's single-file build omits the other source files. Open a folder in VS Code so the project settings load.

All replay and analysis tasks use local files. A live recording starts only when you explicitly run the collector.

## C++ build on this Mac

GNU Make 3.81 runs `/usr/bin/c++`, which resolves to Apple Clang 21.0.0 from Xcode 27.2. It builds native arm64 executables linked with Apple's libc++. The project passes `-std=c++17` for features including `std::filesystem`, `-O2` for optimisation and `-Wall -Wextra` for compiler warnings. The compiler defaults to C++14 on this Mac when the language flag is missing. Activating Conda changes the Python interpreter and leaves this C++ toolchain available.

| Component | Declarations and data layout | Implementation |
|---|---|---|
| Common detection and fees | [detector.hpp](Detector/Shared/detector.hpp) | [detector.cpp](Detector/Shared/detector.cpp) |
| Recording validation | [replay_schema.hpp](Detector/Shared/replay_schema.hpp) | [replay_schema.cpp](Detector/Shared/replay_schema.cpp) |
| Binary packing and writing | [decision.hpp](Detector/Binary/decision.hpp) | [decision.cpp](Detector/Binary/decision.cpp) |
| CSV reporting and edge windows | [csv_route.hpp](Detector/CSV/csv_route.hpp) | [csv_route.cpp](Detector/CSV/csv_route.cpp) |

The binary entry point is [Binary/detector_binary.cpp](Detector/Binary/detector_binary.cpp). The CSV entry point is [CSV/detector_csv.cpp](Detector/CSV/detector_csv.cpp). The [benchmark](Detector%20analysis/benchmark.cpp) links the same implementations with its own timing loop. Run `make compiler-config` and `c++ --version` to check the local settings. Use `make -Bn binary` to print the full build and replay commands without executing them.

## Explore trading fees

Run `make fees RECORDING=A` or `make fees RECORDING=B` and open `Detector analysis/figures/<recording>/14_fee_curve.html` locally. Choose a fee to see simulated net profit, the change from zero fees and the number of profitable fills. Each of the three legs pays the selected percentage.

In **Terminal → Run Task**, choose **Analysis · replay fees and plot profit** to recalculate Figure 14 for either recording. Run [plot_14_fee_curve.py](Detector%20analysis/plot_14_fee_curve.py) directly to redraw it from the saved data. See [fee analysis](Detector%20analysis/README.md#explore-trading-fees) for the method and settings.

## Run in a terminal

Run these commands from this folder. A is 3 December 2026 and B is 16 November 2026. You can also use a full `kraken_...` directory name. Fees are percentages per leg. Without an override the three detector targets use 0.8%, which produced no simulated fills on either saved session. The CPU benchmark uses 0% for every output format.

```sh
make build
make original RECORDING=A FEE=0
make csv RECORDING=A FEE=0
make binary RECORDING=A FEE=0
make compare RECORDING=A
make fees RECORDING=A
make figures RECORDING=B
make timings RECORDING=A
make test
```

`make original` and `make csv` each replace `signals.csv` and `edge_windows.csv` in their own folder. `make binary` replaces `Detector/Binary/decisions.bin`. The checks compare all six fee scenarios and save their own zero-fee binary under `Detector analysis/data/<recording>/`. Re-running the timing task replaces the selected recording’s timing samples and inputs for Figures 07, 08 and 13. Existing quote captures and historical fee runs remain intact.

## Inspect the comparison

Run `make compare RECORDING=A` or substitute B. Open `binary_comparison.csv` and `decisions_0.bin` under `Detector analysis/data/<recording>/`. Run `make figures RECORDING=A` for the gallery under `Detector analysis/figures/<recording>/index.html`.

These are offline Mac replays. The simulated trades assume immediate fills at the recorded top of book. No orders are sent. FPGA and board CPU measurements are still separate experiments.
