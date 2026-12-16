#include <algorithm>
#include <array>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstdint>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <string>
#include <unistd.h>
#include <vector>
#include "../Shared/replay_schema.hpp"

// ===== Choose the recording to replay =====
// Folder name under "Collector/88-byte/Data". Used when no path is given on
// the command line. The session must be exported first:
//   prepare_replay.py '../Data/<session>' --export
constexpr const char* session = "kraken_20261203T121614Z_f6253a8d";
const std::string default_input =
    (std::filesystem::is_directory("Collector/88-byte/Data") ? std::string("") : std::string("../../"))
    + "Collector/88-byte/Data/" + session + "/quotes.bin";

using std::uint32_t;
using std::uint64_t;
using Wide = unsigned __int128;

// Replay values are normalised to these units before they reach the detector.
constexpr uint64_t price_scale = replay::internal_scale;
struct QuoteRecord {
    uint64_t sequence, message_sequence, receive_utc, receive_monotonic, exchange_time;
    uint32_t connection, pair, flags, reserved;
    uint64_t bid, ask, bid_quantity, ask_quantity;
};
static_assert(sizeof(QuoteRecord) == 88, "QuoteRecord must match the 88-byte collector schema");
static_assert(__BYTE_ORDER__ == __ORDER_LITTLE_ENDIAN__, "detector assumes a little-endian host");

// All three pairs in this recording have a base quantity increment of 1e-8.
constexpr uint64_t qty_scale = replay::internal_scale;
constexpr long double usd_scale = static_cast<long double>(qty_scale) * price_scale;

struct Level {
    uint64_t price = 0, quantity = 0, filled = 0;

    void update(uint64_t new_price, uint64_t displayed) {
        // At the same price, retain assumed fills up to the remaining display.
        filled = new_price == price ? std::min(filled, displayed) : 0;
        price = new_price;
        quantity = displayed - filled;
    }
};

// Default taker fees in percent, ordered BTC/USD, ETH/BTC, ETH/USD.
constexpr std::array<double, 3> default_fee_percent{0.80, 0.80, 0.80};
using FeeRates = std::array<uint32_t, 3>;  // Parts per million, 1 ppm = 0.0001%.
constexpr uint64_t fee_scale = 1'000'000;

// Convert a fee percentage to parts per million; reject anything not exactly representable.
bool percent_to_ppm(double pct, uint32_t& ppm_out) {
    if (!std::isfinite(pct) || pct < 0 || pct >= 100) return false;
    const double ppm = pct * 10000;
    if (std::abs(ppm - std::round(ppm)) > 1e-8) return false;
    ppm_out = static_cast<uint32_t>(std::round(ppm));
    return true;
}

bool parse_percent(const char* arg, uint32_t& ppm_out) {
    char* end;
    const double pct = std::strtod(arg, &end);
    return end != arg && *end == '\0' && percent_to_ppm(pct, ppm_out);
}

// Arguments: [quotes.bin] [all_pct | btc_usd_pct eth_btc_pct eth_usd_pct].
// The first argument is a path unless it is a number, so fees can be given alone.
bool read_args(int argc, char** argv, std::string& path, FeeRates& rates) {
    int first_fee = 1;
    uint32_t probe;
    path = default_input;
    if (argc > 1 && !parse_percent(argv[1], probe)) path = argv[first_fee++];
    const int fee_args = argc - first_fee;
    if (fee_args != 0 && fee_args != 1 && fee_args != 3) return false;
    for (size_t pair = 0; pair < rates.size(); ++pair) {
        const bool ok = fee_args == 0
            ? percent_to_ppm(default_fee_percent[pair], rates[pair])
            : parse_percent(argv[first_fee + (fee_args == 3 ? pair : 0)], rates[pair]);
        if (!ok) return false;
    }
    return true;
}

// One continuous period in which a route's gross edge stayed above zero.
struct EdgeWindow {
    uint64_t start_sequence = 0, end_sequence = 0, start_utc_ns = 0;
    uint64_t start_ns = 0, end_ns = 0, quotes = 0;
    long double peak_bps = 0;
    bool sized = false;  // Met the minimum order sizes (zero-fee fill) at least once.
    const char* closed_by = "";

    double duration_ms() const { return (end_ns - start_ns) / 1e6; }
};

// Split the multiplication to preserve fixed-point precision without overflow.
Wide fee_on(Wide value, uint32_t rate) {
    return value / fee_scale * rate + (value % fee_scale * rate + fee_scale - 1) / fee_scale;
}

struct Trade {
    uint64_t btc_units = 0, eth_units = 0;
    Wide spent = 0, received = 0, fees = 0;
    bool btc_limit = false, cross_limit = false, eth_limit = false;
};

Trade size_trade(const std::array<Level, 3>& levels, bool reverse, const FeeRates& rates) {
    const auto& [btc_usd, eth_btc, eth_usd] = levels;
    // Express all displayed sizes in ETH at the cross price before lot rounding.
    const Wide btc_capacity = Wide(btc_usd.quantity) * price_scale;
    const Wide cross_capacity = Wide(eth_btc.quantity) * eth_btc.price;
    const Wide eth_capacity = Wide(eth_usd.quantity) * eth_btc.price;
    const Wide capacity = std::min({btc_capacity, cross_capacity, eth_capacity});
    const uint64_t eth_units = capacity / eth_btc.price;
    const Wide btc_value = Wide(eth_units) * eth_btc.price;
    // Round BTC up when buying it, down when selling what the cross leg delivered.
    const uint64_t btc_units = (btc_value + (reverse ? 0 : price_scale - 1)) / price_scale;
    const Wide btc_usd_value = Wide(btc_units) * btc_usd.price;
    const Wide eth_usd_value = Wide(eth_units) * eth_usd.price;
    constexpr Wide unit = Wide(qty_scale) * price_scale;
    if (btc_units < 6000 || eth_units < 200000 || btc_usd_value < unit / 2 ||
        eth_usd_value < unit / 2 || btc_value < unit / 50000) return {};

    const Wide spent = reverse ? eth_usd_value : btc_usd_value;
    const Wide received = reverse ? btc_usd_value : eth_usd_value;
    if (received <= spent) return {};

    // Pre-funded legs. Value the cross fee in USD at this route's BTC/USD price.
    const Wide cross_usd_value = btc_value / price_scale * btc_usd.price
                               + btc_value % price_scale * btc_usd.price / price_scale;
    Wide remaining = received - spent;
    for (Wide fee : {fee_on(btc_usd_value, rates[0]), fee_on(cross_usd_value, rates[1]),
                     fee_on(eth_usd_value, rates[2])}) {
        if (fee >= remaining) return {};
        remaining -= fee;
    }
    return {btc_units, eth_units, spent, received, received - spent - remaining,
            capacity == btc_capacity, capacity == cross_capacity, capacity == eth_capacity};
}

struct Route {
    bool reverse = false;
    std::array<Level, 3> levels{};
    bool filled_this_run = false;
    uint64_t fills = 0, positive_quotes = 0;
    Wide net_profit = 0;
    // Edge-window tracking; enabled only on the fee-independent zero-fee scenario.
    bool track_windows = false, in_window = false;
    EdgeWindow current;
    std::vector<EdgeWindow> windows;

    void close_window(const QuoteRecord& q, const char* reason) {
        if (!in_window) return;
        current.end_sequence = q.sequence;
        current.end_ns = q.receive_monotonic;
        current.closed_by = reason;
        windows.push_back(current);
        in_window = false;
    }

    const char* name() const { return reverse ? "USD-ETH-BTC-USD" : "USD-BTC-ETH-USD"; }

    void update(const QuoteRecord& q) {
        const bool sell = reverse ? q.pair != 2 : q.pair == 2;
        levels[q.pair].update(sell ? q.bid : q.ask, sell ? q.bid_quantity : q.ask_quantity);
    }

    void evaluate(const QuoteRecord& q, const FeeRates& rates, bool write_csv) {
        const uint64_t sequence = q.sequence;
        const Wide via_btc = Wide(levels[0].price) * levels[1].price;
        const Wide direct = Wide(levels[2].price) * price_scale;
        const Wide cost = reverse ? direct : via_btc;
        const Wide proceeds = reverse ? via_btc : direct;
        const bool positive = proceeds > cost;
        if (!positive) filled_this_run = false;
        positive_quotes += positive;
        Trade trade;
        if (positive && !filled_this_run) trade = size_trade(levels, reverse, rates);
        const bool fill = trade.eth_units != 0;
        if (fill) {
            for (size_t pair = 0; pair < levels.size(); ++pair) {
                const uint64_t used = pair == 0 ? trade.btc_units : trade.eth_units;
                levels[pair].filled += used;
                levels[pair].quantity -= used;
            }
            filled_this_run = true;
            ++fills;
            net_profit += trade.received - trade.spent - trade.fees;
        }
        const Wide difference = positive ? proceeds - cost : cost - proceeds;
        const long double edge_bps = (positive ? 10000.L : -10000.L) * difference / cost;
        if (track_windows) {
            if (positive) {
                if (!in_window) {
                    current = {};
                    current.start_sequence = sequence;
                    current.start_utc_ns = q.receive_utc;
                    current.start_ns = q.receive_monotonic;
                    in_window = true;
                }
                ++current.quotes;
                current.peak_bps = std::max(current.peak_bps, edge_bps);
                current.sized |= fill;
            } else {
                close_window(q, "edge_closed");
            }
        }
        if (!write_csv) return;

        std::cout << sequence << ',' << std::setprecision(6) << (difference ? edge_bps : 0.L)
                  << ',' << fill << ",,,,,,,," << name() << ",,\n";
        if (!fill) return;

        const Wide gross = trade.received - trade.spent;
        const Wide net = gross - trade.fees;
        std::cout << sequence << ",,,gross_profit_usd," << std::setprecision(10) << gross / usd_scale
                  << ',' << std::setprecision(8) << trade.btc_units / static_cast<long double>(qty_scale)
                  << ',' << trade.eth_units / static_cast<long double>(qty_scale)
                  << ',' << std::setprecision(10) << trade.spent / usd_scale << ',' << trade.received / usd_scale
                  << ",1," << name() << ',' << trade.fees / usd_scale << ',' << net / usd_scale << '\n';
        std::cout << sequence << ",,,limiting_order,";
        if (trade.btc_limit) std::cout << (reverse ? "BTC/USD bid" : "BTC/USD ask");
        if (trade.cross_limit) {
            if (trade.btc_limit) std::cout << '|';
            std::cout << (reverse ? "ETH/BTC bid" : "ETH/BTC ask");
        }
        if (trade.eth_limit) {
            if (trade.btc_limit || trade.cross_limit) std::cout << '|';
            std::cout << (reverse ? "ETH/USD ask" : "ETH/USD bid");
        }
        std::cout << ",,,,,," << name() << ",,\n";
    }
};

// Nearest-rank percentile of an ascending vector.
double percentile(const std::vector<double>& sorted, double q) {
    const size_t rank = static_cast<size_t>(std::ceil(q * sorted.size()));
    return sorted[rank == 0 ? 0 : rank - 1];
}

// Print duration statistics for completed windows whose peak edge reached min_bps.
void summarise_windows(const Route& route, double min_bps) {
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
bool write_windows(const std::array<Route, 2>& routes, const std::string& out) {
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
                  << "Without a path, replays the session set at the top of detector_original.cpp.\n"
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
    std::array<Route, 2> routes{};
    routes[1].reverse = true;
    // Zero-fee fills use their own liquidity and one-fill-per-opportunity state.
    std::array<Route, 2> baseline = routes;
    for (auto& route : baseline) route.track_windows = true;
    constexpr FeeRates zero_fees{};
    uint32_t connection = 0;
    unsigned snapshots = 0;
    uint64_t records = 0, evaluated = 0;
    uint64_t first_evaluated_ns = 0;
    QuoteRecord quote, previous{};
    while (input.read(reinterpret_cast<char*>(&quote), sizeof quote)) {
        ++records;
        if (!scales.price.convert(quote.bid) || !scales.price.convert(quote.ask) ||
            !scales.quantity.convert(quote.bid_quantity) ||
            !scales.quantity.convert(quote.ask_quantity)) {
            std::cerr << "Quote price or quantity cannot be represented exactly at 1e-8"
                      << " at record " << records << '\n';
            return 1;
        }
        if (quote.sequence != records || quote.pair >= 3 ||
            quote.bid == 0 || quote.bid >= quote.ask) {
            std::cerr << "Invalid quote at record " << records << '\n';
            return 1;
        }
        if (quote.connection != connection) {
            // A reconnect cuts any open window short at the last quote of the old connection.
            for (auto& route : baseline) route.close_window(previous, "connection_reset");
            connection = quote.connection;
            snapshots = 0;
            for (auto* scenario : {&routes, &baseline}) {
                for (auto& route : *scenario) {
                    route.levels = {};
                    route.filled_this_run = false;
                }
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
