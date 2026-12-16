// Offline fee experiment. Load the 88-byte quotes once and replay the book
// independently for each fee supplied on stdin. No detector output files.
#include "../Detector/Shared/detector.hpp"
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <stdexcept>
#include <vector>

static std::vector<QuoteRecord> load_quotes(const std::string& path) {
    std::ifstream in(path, std::ios::binary);
    if (!in) throw std::runtime_error("Cannot open " + path);
    const auto scales = replay::verify_schema(path, in, sizeof(QuoteRecord));
    std::vector<QuoteRecord> data;
    data.reserve(std::filesystem::file_size(path) / sizeof(QuoteRecord));
    QuoteRecord q{};
    while (in.read(reinterpret_cast<char*>(&q), sizeof q)) {
        if (!normalise_quote(q, scales, data.size() + 1))
            throw std::runtime_error("Invalid quote in fee replay");
        data.push_back(q);
    }
    if (!in.eof() || in.bad() || in.gcount() || data.empty())
        throw std::runtime_error("Empty or incomplete quote stream");
    return data;
}

static void simulate(const std::vector<QuoteRecord>& data, uint32_t ppm) {
    const FeeRates rates{ppm, ppm, ppm};
    std::array<Route, 2> routes{};
    routes[1].reverse = true;
    uint32_t connection = 0;
    unsigned snapshots = 0;
    Wide paid = 0;
    for (const auto& q : data) {
        if (q.connection != connection) {
            connection = q.connection;
            snapshots = 0;
            for (auto& route : routes) route.levels = {};
        }
        if (q.flags & 1u) snapshots |= 1u << q.pair;
        for (auto& route : routes) route.update(q);
        if (snapshots != 0b111) continue;
        for (auto& route : routes) paid += route.detect(rates).trade.fees;
    }
    const auto& [forward, reverse] = routes;
    const Wide net = forward.net_profit + reverse.net_profit;
    // Gross and fees refer to the fills accepted at this rate only.
    std::cout << ppm << ',' << forward.fills + reverse.fills << ','
              << (net + paid) / usd_scale << ',' << paid / usd_scale << ',' << net / usd_scale
              << ',' << forward.fills << ',' << reverse.fills << ','
              << forward.net_profit / usd_scale << ',' << reverse.net_profit / usd_scale << '\n';
}

int main(int argc, char** argv) try {
    if (argc != 2) throw std::runtime_error("Pass a quotes.bin path and fee percentages on stdin");
    const auto data = load_quotes(argv[1]);
    std::cout << "fee_ppm,fills,gross_usd,fees_usd,net_usd,forward_fills,reverse_fills,"
                 "forward_net_usd,reverse_net_usd\n" << std::fixed << std::setprecision(16);
    std::string fee;
    while (std::cin >> fee) {
        uint32_t ppm = 0;
        if (!parse_percent(fee.c_str(), ppm))
            throw std::runtime_error("Invalid fee percentage: " + fee);
        simulate(data, ppm);
    }
    return std::cout.flush() && std::cin.eof() ? 0 : 1;
} catch (const std::exception& e) {
    std::cerr << "Fee sweep failed: " << e.what() << '\n';
    return 1;
}
