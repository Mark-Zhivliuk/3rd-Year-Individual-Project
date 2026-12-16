#include "detector.hpp"

#include <algorithm>
#include <cmath>
#include <cstdlib>
#include <filesystem>
#include <iostream>
#include <system_error>

namespace {

constexpr const char* session = "kraken_20261203T121614Z_f6253a8d";
constexpr uint64_t fee_scale = 1'000'000;

// A project executable may be launched from a different working directory.
// A temporary build can still locate the capture from the workspace.
std::string default_input(const char* program) {
    namespace fs = std::filesystem;
    const auto relative = fs::path("Collector/88-byte/Data") / session / "quotes.bin";
    std::error_code ec;
    const auto executable = fs::canonical(program, ec);
    const auto cwd = fs::current_path(ec);
    for (auto dir : {executable.parent_path(), cwd}) {
        for (int depth = 0; depth <= 2 && !dir.empty(); ++depth) {
            const auto candidate = dir / relative;
            if (fs::is_regular_file(candidate, ec)) return candidate.string();
            dir = dir.parent_path();
        }
    }
    return relative.string();
}

// Convert a fee percentage to parts per million; reject anything not exactly representable.
bool percent_to_ppm(double pct, uint32_t& ppm_out) {
    if (!std::isfinite(pct) || pct < 0 || pct >= 100) return false;
    const double ppm = pct * 10000;
    if (std::abs(ppm - std::round(ppm)) > 1e-8) return false;
    ppm_out = static_cast<uint32_t>(std::round(ppm));
    return true;
}

// Split the multiplication to preserve fixed-point precision without overflow.
Wide fee_on(Wide value, uint32_t rate) {
    return value / fee_scale * rate + (value % fee_scale * rate + fee_scale - 1) / fee_scale;
}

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

}  // namespace

bool parse_percent(const char* arg, uint32_t& ppm_out) {
    char* end;
    const double pct = std::strtod(arg, &end);
    return end != arg && *end == '\0' && percent_to_ppm(pct, ppm_out);
}

// Arguments: [quotes.bin] [all_pct | btc_usd_pct eth_btc_pct eth_usd_pct].
// The first argument is a path unless it is a number, so fees can be given alone.
bool read_args(int argc, char** argv, std::string& path, FeeRates& rates, int first_arg) {
    int first_fee = first_arg;
    uint32_t probe;
    if (argc > first_arg && !parse_percent(argv[first_arg], probe)) path = argv[first_fee++];
    else path = default_input(argv[0]);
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

// Both output formats reject the same corrupt or unrepresentable replay records.
bool normalise_quote(QuoteRecord& quote, const replay::ReplayScales& scales, uint64_t records) {
    if (!scales.price.convert(quote.bid) || !scales.price.convert(quote.ask) ||
        !scales.quantity.convert(quote.bid_quantity) ||
        !scales.quantity.convert(quote.ask_quantity)) {
        std::cerr << "Quote price or quantity cannot be represented exactly at 1e-8"
                  << " at record " << records << '\n';
        return false;
    }
    if (quote.sequence != records || quote.pair >= 3 ||
        quote.bid == 0 || quote.bid >= quote.ask) {
        std::cerr << "Invalid quote at record " << records << '\n';
        return false;
    }
    return true;
}

void Level::update(uint64_t new_price, uint64_t displayed) {
    // At the same price, retain assumed fills up to the remaining display.
    filled = new_price == price ? std::min(filled, displayed) : 0;
    price = new_price;
    quantity = displayed - filled;
}

bool Evaluation::positive() const { return proceeds > cost; }
bool Evaluation::filled() const { return trade.eth_units != 0; }

const char* Route::name() const {
    return reverse ? "USD-ETH-BTC-USD" : "USD-BTC-ETH-USD";
}

void Route::update(const QuoteRecord& q) {
    const bool sell = reverse ? q.pair != 2 : q.pair == 2;
    levels[q.pair].update(sell ? q.bid : q.ask, sell ? q.bid_quantity : q.ask_quantity);
}

Evaluation Route::detect(const FeeRates& rates) {
    const Wide via_btc = Wide(levels[0].price) * levels[1].price;
    const Wide direct = Wide(levels[2].price) * price_scale;
    const Wide cost = reverse ? direct : via_btc;
    const Wide proceeds = reverse ? via_btc : direct;
    const bool positive = proceeds > cost;
    positive_quotes += positive;
    // A positive window can contain multiple fills. Each level already
    // excludes consumed size, so only remaining liquidity can be used.
    const Trade trade = positive ? size_trade(levels, reverse, rates) : Trade{};
    const bool fill = trade.eth_units != 0;
    if (fill) {
        for (size_t pair = 0; pair < levels.size(); ++pair) {
            const uint64_t used = pair == 0 ? trade.btc_units : trade.eth_units;
            levels[pair].filled += used;
            levels[pair].quantity -= used;
        }
        ++fills;
        net_profit += trade.received - trade.spent - trade.fees;
    }
    return {cost, proceeds, trade};
}
