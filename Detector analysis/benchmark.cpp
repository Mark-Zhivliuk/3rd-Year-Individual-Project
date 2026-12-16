// Time the same in-memory quotes using the production decision and reporting code.
#include "../Detector/Binary/decision.hpp"
#include "../Detector/CSV/csv_route.hpp"
#include <algorithm>
#include <atomic>
#include <chrono>
#include <cstdio>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <type_traits>
#include <vector>

using Clock = std::chrono::steady_clock;
enum class Path { core, packed, memory, binary_file, csv, csv_flush };

static int64_t elapsed(Clock::time_point start) {
    std::atomic_signal_fence(std::memory_order_seq_cst);
    return std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now() - start).count();
}

static bool save(const char* name, const std::vector<int64_t>& times) {
    std::ofstream log(name, std::ios::binary);
    log.write(reinterpret_cast<const char*>(times.data()), times.size() * sizeof(int64_t));
    return bool(log.flush());
}

template<Path mode, size_t step = 1>
int measure(const std::vector<QuoteRecord>& data) {
    constexpr bool csv = mode == Path::csv || mode == Path::csv_flush;
    constexpr bool ram = mode == Path::memory || mode == Path::packed;
    constexpr FeeRates zero{};
    const auto n = data.size();
    std::array<std::conditional_t<csv, CsvRoute, Route>, 2> routes{};
    routes[1].reverse = true;
    for (size_t j = 0; j < 2; ++j)
        for (auto& r : routes) r.update(data[j]);
    if constexpr (csv) {
        std::cout << "sequence,gross_edge_bps,signal,detail,value,btc_to_trade,eth_to_trade,usd_cost,"
                     "usd_proceeds,meets_minimums,direction,fees_usd,net_profit_usd\n" << std::fixed;
    }
    // Allocate and touch storage before the timed interval.
    std::vector<binary::Decision> output(ram ? n-2 : 0);
    std::vector<int64_t> durations((n-2+step-1)/step);
    for (size_t i = 2; i < n; i += step) {
        const size_t stop = std::min(n, i+step);
        const auto start = Clock::now();
        std::atomic_signal_fence(std::memory_order_seq_cst);
        for (size_t j = i; j < stop; ++j) {
            const auto& q = data[j];
            for (auto& r : routes) r.update(q);
            if constexpr (csv) {
                for (auto& r : routes) r.evaluate(q, zero, true);
                if constexpr (mode == Path::csv_flush) std::cout.flush();
            } else if constexpr (mode == Path::core) {
                for (auto& r : routes) r.detect(zero);
            } else {
                const auto result = binary::evaluate(routes, q, zero);
                if constexpr (ram) output[j-2] = result;
                else binary::write(std::cout, result);
            }
        }
        durations[(i-2)/step] = elapsed(start);
    }
    if constexpr (ram) {
        // Only now publish the memory buffer for byte-by-byte verification.
        std::cout.write(reinterpret_cast<const char*>(output.data()), output.size()*sizeof(output[0]));
    }
    if (!std::cout.flush() || !save("times.bin", durations)) return 3;
    if constexpr (mode == Path::memory) {
        // Back-to-back reads show the clock's granularity. Never subtract percentiles.
        for (auto& d : durations) {
            const auto start = Clock::now();
            std::atomic_signal_fence(std::memory_order_seq_cst);
            d = elapsed(start);
        }
        if (!save("clock.bin", durations)) return 3;
    }
    for (const auto& r : routes)
        std::cerr << r.fills << " " << std::setprecision(16) << r.net_profit / usd_scale << "\n";
    return 0;
}

int main(int argc, char** argv) try {
    if (argc != 4) {
        std::cerr << "Use measure_cpu.py to benchmark a recording.\n";
        return 2;
    }
    const std::string mode = argv[2];
    std::ifstream file(argv[1], std::ios::binary);
    const auto scales = replay::verify_schema(argv[1], file, sizeof(QuoteRecord));
    const auto n = std::stoull(argv[3]);
    if (n < 4 || n != std::filesystem::file_size(argv[1]) / sizeof(QuoteRecord)) return 2;
    std::vector<QuoteRecord> data(n);
    if (!file.read(reinterpret_cast<char*>(data.data()), n * sizeof(QuoteRecord))
        || file.peek() != EOF) return 2;
    unsigned mask = 0;
    for (size_t i = 0; i < n; ++i) {
        auto& q = data[i];
        if (q.connection != data[0].connection || !normalise_quote(q, scales, i+1)) return 2;
        if (i < 3 && (q.flags & 1)) mask |= 1u << q.pair;
    }
    if (mask != 7) return 2;
    std::ios::sync_with_stdio(false);
    if (mode == "core") return measure<Path::core, 256>(data);
    if (mode == "packed") return measure<Path::packed, 256>(data);
    if (mode == "binary_block") return measure<Path::binary_file, 256>(data);
    if (mode == "csv_block") return measure<Path::csv, 256>(data);
    if (mode == "memory") return measure<Path::memory>(data);
    if (mode == "binary") return measure<Path::binary_file>(data);
    if (mode == "buffer") return measure<Path::csv>(data);
    if (mode == "flush") return measure<Path::csv_flush>(data);
    return 2;
} catch (const std::exception& e) {
    std::cerr << "Benchmark failed: " << e.what() << '\n';
    return 1;
}
