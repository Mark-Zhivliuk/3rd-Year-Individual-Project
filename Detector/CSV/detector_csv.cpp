// Replay with CSV diagnostics and opportunity-window reports.
#include "csv_route.hpp"
#include <algorithm>
#include <cmath>
#include <cstdio>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <unistd.h>
#include <vector>

// Nearest-rank percentile of an ascending vector.
double percentile(const std::vector<double>& sorted, double q) {
    const size_t rank = static_cast<size_t>(std::ceil(q * sorted.size()));
    return sorted[rank == 0 ? 0 : rank - 1];
}

// Print duration statistics for completed windows whose peak edge reached min_bps.
void summarise_windows(const CsvRoute& route, double min_bps) {
    std::vector<double> durations;
    uint64_t sized = 0;
    for (const auto& w : route.windows) {
        if (w.peak_bps < min_bps || std::string(w.closed_by) != "edge_closed") continue;
        durations.push_back(w.duration_ms());
        sized += w.sized;
    }
    std::cerr << "  peak >= " << std::setw(2) << std::setprecision(0) << min_bps << " bps: "
              << std::setw(6) << durations.size() << " windows";
    if (durations.empty()) {
        std::cerr << '\n';
        return;
    }
    std::sort(durations.begin(), durations.end());
    std::cerr << std::setprecision(1)
              << " | duration ms: median " << percentile(durations, 0.5)
              << ", p90 " << percentile(durations, 0.9)
              << ", p99 " << percentile(durations, 0.99)
              << ", max " << durations.back()
              << " | met min sizes: " << sized << '\n';
}

// Write every window to edge_windows.csv. Windows do not depend on fees, so runs in
// parallel write identical content; a temporary file and rename keep the file whole.
bool write_windows(const std::array<CsvRoute, 2>& routes, const std::string& out) {
    const std::string tmp = out + ".tmp" + std::to_string(getpid());
    {
        std::ofstream file(tmp);
        file << "direction,start_sequence,end_sequence,start_utc_ns,duration_ms,quotes,"
                "peak_edge_bps,met_min_sizes,closed_by\n" << std::fixed;
        for (const auto& route : routes)
            for (const auto& w : route.windows)
                file << route.name() << ',' << w.start_sequence << ',' << w.end_sequence << ','
                     << w.start_utc_ns << ',' << std::setprecision(3) << w.duration_ms() << ','
                     << w.quotes << ',' << std::setprecision(4) << w.peak_bps << ','
                     << w.sized << ',' << w.closed_by << '\n';
        if (!file.flush()) return false;
    }
    return std::rename(tmp.c_str(), out.c_str()) == 0;
}

int main(int argc, char** argv) {
    FeeRates rates;
    std::string path;
    if (!read_args(argc, argv, path, rates)) {
        std::cerr << "Usage: detector [quotes.bin] [all_pct | btc_usd_pct eth_btc_pct eth_usd_pct]\n"
                  << "Without a path, replays the session set in Shared/detector.cpp.\n"
                  << "Percentages must be in [0, 100) with up to four decimal places.\n";
        return 1;
    }
    std::ifstream input(path, std::ios::binary);
    if (!input) {
        std::cerr << "Cannot open " << path << '\n'
                  << "Check the session name and that prepare_replay.py --export was run.\n";
        return 1;
    }
    replay::ReplayScales scales;
    try {
        scales = replay::verify_schema(path, input, sizeof(QuoteRecord));
    } catch (const std::exception& error) {
        std::cerr << "Cannot replay " << path << ": " << error.what() << '\n';
        return 1;
    }
    std::cerr << "Reading " << path << '\n';

    std::ios::sync_with_stdio(false);
    std::cout << "sequence,gross_edge_bps,signal,detail,value,btc_to_trade,eth_to_trade,usd_cost,"
                 "usd_proceeds,meets_minimums,direction,fees_usd,net_profit_usd\n" << std::fixed;
    std::array<CsvRoute, 2> routes{};
    routes[1].reverse = true;
    // Zero-fee fills consume their own independent copy of the liquidity.
    std::array<CsvRoute, 2> baseline = routes;
    for (auto& route : baseline) route.track_windows = true;
    constexpr FeeRates zero_fees{};
    uint32_t connection = 0;
    unsigned snapshots = 0;
    uint64_t records = 0, evaluated = 0;
    uint64_t first_evaluated_ns = 0;
    QuoteRecord quote, previous{};
    while (input.read(reinterpret_cast<char*>(&quote), sizeof quote)) {
        ++records;
        if (!normalise_quote(quote, scales, records)) return 1;
        if (quote.connection != connection) {
            // A reconnect cuts any open window short at the last quote of the old connection.
            for (auto& route : baseline) route.close_window(previous, "connection_reset");
            connection = quote.connection;
            snapshots = 0;
            for (auto* scenario : {&routes, &baseline}) {
                for (auto& route : *scenario) route.levels = {};
            }
        }
        if (quote.flags & 1u) snapshots |= 1u << quote.pair;
        for (auto& route : routes) route.update(quote);
        for (auto& route : baseline) route.update(quote);
        previous = quote;
        if (snapshots != 0b111) continue;
        for (auto& route : routes) route.evaluate(quote, rates, true);
        for (auto& route : baseline) route.evaluate(quote, zero_fees, false);
        if (evaluated++ == 0) first_evaluated_ns = quote.receive_monotonic;
    }
    if (!input.eof() || input.bad() || input.gcount() != 0) {
        std::cerr << "Incomplete record or input read error\n";
        return 1;
    }
    for (auto& route : baseline) route.close_window(previous, "end_of_data");
    std::cerr << "Fees (BTC/USD, ETH/BTC, ETH/USD): " << std::fixed << std::setprecision(4)
              << rates[0] / 10000.0 << "%, " << rates[1] / 10000.0 << "%, " << rates[2] / 10000.0 << "%\n";
    std::cerr << records << " quotes, " << evaluated << " decisions per direction\n";
    for (const auto& route : routes)
        std::cerr << route.name() << ": " << route.positive_quotes << " positive-edge quotes, "
                  << route.fills << " profitable fills after fees\n";
    std::cerr << "Total profitable fills after fees: " << routes[0].fills + routes[1].fills << '\n'
              << "Total gross profit before fees: $" << std::setprecision(10)
              << (baseline[0].net_profit + baseline[1].net_profit) / usd_scale
              << " (" << baseline[0].fills + baseline[1].fills << " assumed fills at zero fees)\n"
              << "Total net profit after fees: $" << (routes[0].net_profit + routes[1].net_profit) / usd_scale << '\n';

    // Edge windows: how long each positive gross edge stayed open, measured on our
    // receive clock. Resolution is limited by how often Kraken sent updates.
    const double observed_ms = (previous.receive_monotonic - first_evaluated_ns) / 1e6;
    std::cerr << "\nEdge windows (gross edge > 0 before fees; completed windows only)\n";
    for (const auto& route : baseline) {
        double open_ms = 0;
        uint64_t cut_short = 0;
        for (const auto& w : route.windows) {
            open_ms += w.duration_ms();
            cut_short += std::string(w.closed_by) != "edge_closed";
        }
        std::cerr << route.name() << ": " << route.windows.size() << " windows, edge positive "
                  << std::setprecision(2) << (observed_ms > 0 ? 100 * open_ms / observed_ms : 0)
                  << "% of the time";
        if (cut_short) std::cerr << " (" << cut_short << " cut short by reconnect or end of data)";
        std::cerr << '\n';
        for (double min_bps : {0.0, 1.0, 3.0, 5.0, 10.0}) summarise_windows(route, min_bps);
    }
    const std::string windows_file = "edge_windows.csv";
    if (!write_windows(baseline, windows_file)) {
        std::cerr << "Cannot write " << windows_file << '\n';
        return 1;
    }
    std::cerr << "Windows written to " << windows_file << '\n';
    return std::cout.flush() ? 0 : 1;
}
