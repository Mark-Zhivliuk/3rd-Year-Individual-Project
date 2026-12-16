// 88-byte Kraken replay -> 16-byte decisions. No CSV reporting or file timing.
#include "decision.hpp"
#include <cstdio>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <stdexcept>
#include <unistd.h>

namespace fs = std::filesystem;

static bool replay_binary(std::ifstream& in, const replay::ReplayScales& scales,
                          const FeeRates& fees, std::ostream& out) {
    std::array<Route, 2> routes{};
    routes[1].reverse = true;
    std::uint32_t connection = 0;
    unsigned snapshots = 0;
    std::uint64_t records = 0, decisions = 0;
    QuoteRecord q{};
    while (in.read(reinterpret_cast<char*>(&q), sizeof q)) {
        if (!normalise_quote(q, scales, ++records)) return false;
        if (connection != q.connection) {
            connection = q.connection;
            snapshots = 0;
            for (auto& route : routes) route.levels = {};
        }
        if (q.flags & 1u) snapshots |= 1u << q.pair;
        for (auto& route : routes) route.update(q);
        if (snapshots != 0b111) continue;
        binary::write(out, binary::evaluate(routes, q, fees));
        if (!out) throw std::runtime_error("Decision write failed");
        ++decisions;
    }
    if (!in.eof() || in.bad() || in.gcount() != 0)
        throw std::runtime_error("Incomplete record or input read error");
    if (!out.flush()) throw std::runtime_error("Failed to flush the decision stream");
    std::cerr << records << " quotes, " << decisions << " decisions, "
              << decisions * sizeof(binary::Decision) << " bytes\n";
    for (const auto& r : routes)
        std::cerr << r.name() << ": " << r.positive_quotes << " positive-edge quotes, "
                  << r.fills << " profitable fills after fees\n";
    std::cerr << "Total profitable fills after fees: " << routes[0].fills + routes[1].fills
              << "\nTotal net profit after fees: $" << std::fixed << std::setprecision(10)
              << (routes[0].net_profit + routes[1].net_profit) / usd_scale << '\n';
    return true;
}

int main(int argc, char** argv) {
    fs::path output = "decisions.bin";
    int first_arg = 1;
    if (argc >= 3 && std::string(argv[1]) == "-o") {
        output = argv[2];
        first_arg = 3;
    }
    FeeRates fees{};
    std::string input;
    if (!read_args(argc, argv, input, fees, first_arg) || input == "--help" || input == "-o") {
        std::cerr << "Usage: detector_binary [-o decisions.bin] [quotes.bin] "
                     "[all_pct | btc_usd_pct eth_btc_pct eth_usd_pct]\n";
        return input == "--help" ? 0 : 2;
    }
    const auto temp = output.string() + ".tmp." + std::to_string(getpid());
    bool writing = false;
    try {
        std::ifstream in(input, std::ios::binary);
        if (!in) throw std::runtime_error("Cannot open " + input);
        const auto scales = replay::verify_schema(input, in, sizeof(QuoteRecord));
        std::cerr << "Reading " << input << "\nFees (BTC/USD, ETH/BTC, ETH/USD): "
                  << std::fixed << std::setprecision(4) << fees[0] / 10000.0 << "%, "
                  << fees[1] / 10000.0 << "%, " << fees[2] / 10000.0 << "%\n";
        if (output.extension() != ".bin" || output.filename() == "quotes.bin" ||
            fs::is_symlink(output) || (fs::exists(output) &&
            (!fs::is_regular_file(output) || fs::equivalent(input, output))))
            throw std::runtime_error("Choose a separate .bin output file for decisions");
        if (fs::exists(temp) || fs::is_symlink(temp))
            throw std::runtime_error("Staging file already exists: " + temp);
        // Publish only a completely validated replay. Leave earlier results
        // untouched on invalid quotes, a failed write, or an interrupted run.
        std::ofstream out(temp, std::ios::binary);
        if (!out) throw std::runtime_error("Cannot open " + temp);
        writing = true;
        const bool valid = replay_binary(in, scales, fees, out);
        out.close();
        if (!out) throw std::runtime_error("Cannot close " + temp);
        if (!valid) {
            std::remove(temp.c_str());
            return 1;
        }
        fs::rename(temp, output);
        writing = false;
        std::cerr << "Saved " << fs::absolute(output).lexically_normal() << '\n';
        return 0;
    } catch (const std::exception& e) {
        if (writing) std::remove(temp.c_str());
        std::cerr << "Cannot replay: " << e.what() << '\n';
        return 1;
    }
}
