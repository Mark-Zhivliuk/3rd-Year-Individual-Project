# Run from the project root. Override RECORDING=A/B/kraken_... and FEE=0.005.
CXXFLAGS := -std=c++17 -O2 -Wall -Wextra
PYTHON ?= $(or $(wildcard $(HOME)/miniconda3/envs/elec0036/bin/python),python3)
ANALYSIS_DIR := Detector analysis
RECORDING ?= A
FEE ?= 0.8
A := kraken_20261203T121614Z_f6253a8d
B := kraken_20261116T200138Z_fb0f15f2
SESSION := $(if $(filter A B,$(RECORDING)),$($(RECORDING)),$(RECORDING))
QUOTES := ../../Collector/88-byte/Data/$(SESSION)/quotes.bin
SCHEMA := Detector/Shared/replay_schema.cpp Detector/Shared/replay_schema.hpp $(wildcard Detector/Shared/third_party/*.h)
ENGINE := Detector/Shared/detector.cpp Detector/Shared/detector.hpp $(SCHEMA)
BINARY_IO := Detector/Binary/decision.cpp Detector/Binary/decision.hpp
CSV_IO := Detector/CSV/csv_route.cpp Detector/CSV/csv_route.hpp
BINARY_EXE := Detector/Binary/detector_binary
CSV_EXE := Detector/CSV/detector
ORIGINAL_EXE := Detector/Original/detector

.PHONY: build original csv binary compare fees figures timings test
.PHONY: compile-binary compile-csv compile-benchmark compile-fees compiler-config
build: $(BINARY_EXE) $(CSV_EXE) $(ORIGINAL_EXE)

# Headers trigger a rebuild. Only .cpp files are compiled and linked.
# The compile-* targets let tests and analyses build private copies with OUTPUT=...
$(BINARY_EXE) compile-binary: Detector/Binary/detector_binary.cpp $(BINARY_IO) $(ENGINE) Makefile
	$(CXX) $(CXXFLAGS) $(filter %.cpp,$^) -o "$(or $(OUTPUT),$(BINARY_EXE))"

$(CSV_EXE) compile-csv: Detector/CSV/detector_csv.cpp $(CSV_IO) $(ENGINE) Makefile
	$(CXX) $(CXXFLAGS) $(filter %.cpp,$^) -o "$(or $(OUTPUT),$(CSV_EXE))"

$(ORIGINAL_EXE): Detector/Original/detector_original.cpp $(SCHEMA) Makefile
	$(CXX) $(CXXFLAGS) $(filter %.cpp,$^) -o "$@"

compile-benchmark: $(BINARY_IO) $(CSV_IO) $(ENGINE)
	$(CXX) $(CXXFLAGS) "$(ANALYSIS_DIR)/benchmark.cpp" $(filter %.cpp,$^) -o "$(or $(OUTPUT),$(ANALYSIS_DIR)/benchmark)"

compile-fees: $(ENGINE)
	$(CXX) $(CXXFLAGS) "$(ANALYSIS_DIR)/fee_sweep.cpp" $(filter %.cpp,$^) -o "$(or $(OUTPUT),$(ANALYSIS_DIR)/fee_sweep)"

compiler-config:
	@printf '%s\n' "$(CXX)" "$(CXXFLAGS)"

binary: $(BINARY_EXE)
	cd Detector/Binary && ./detector_binary "$(QUOTES)" $(FEE)

csv: $(CSV_EXE)
	cd Detector/CSV && ./detector "$(QUOTES)" $(FEE) > signals.csv.tmp && mv signals.csv.tmp signals.csv

original: $(ORIGINAL_EXE)
	cd Detector/Original && ./detector "$(QUOTES)" $(FEE) > signals.csv.tmp && mv signals.csv.tmp signals.csv

compare:
	"$(PYTHON)" -B "$(ANALYSIS_DIR)/binary_comparison.py" "$(RECORDING)"

fees:
	cd "$(ANALYSIS_DIR)" && "$(PYTHON)" -B export_inputs.py "$(RECORDING)" --only 14 --refresh
	cd "$(ANALYSIS_DIR)" && "$(PYTHON)" -B plot_14_fee_curve.py "$(RECORDING)"

figures:
	"$(PYTHON)" -B "$(ANALYSIS_DIR)/plot_all.py" "$(RECORDING)"

timings:
	cd "$(ANALYSIS_DIR)" && "$(PYTHON)" -B measure_cpu.py "$(RECORDING)"
	cd "$(ANALYSIS_DIR)" && "$(PYTHON)" -B export_inputs.py "$(RECORDING)" --only 7 --refresh
	cd "$(ANALYSIS_DIR)" && "$(PYTHON)" -B export_inputs.py "$(RECORDING)" --only 8 --refresh
	cd "$(ANALYSIS_DIR)" && "$(PYTHON)" -B export_inputs.py "$(RECORDING)" --only 13 --refresh
	$(MAKE) figures

test:
	cd Collector/88-byte/Code && "$(PYTHON)" -B -m unittest test_collector
	"$(PYTHON)" -B Detector/CSV/test_detector.py
	"$(PYTHON)" -B Detector/Binary/test_binary.py
	"$(PYTHON)" -B "$(ANALYSIS_DIR)/test_fee_curve.py"
