#pragma once

// Interface shared by the CSV detector, binary detector and benchmark.
#include "replay_schema.hpp"
#include <array>
#include <cstdint>
#include <string>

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
    void update(uint64_t new_price, uint64_t displayed);
};

// Default taker fees in percent, ordered BTC/USD, ETH/BTC, ETH/USD.
constexpr std::array<double, 3> default_fee_percent{0.80, 0.80, 0.80};
using FeeRates = std::array<uint32_t, 3>;  // Parts per million, 1 ppm = 0.0001%.

bool parse_percent(const char* arg, uint32_t& ppm_out);
bool read_args(int argc, char** argv, std::string& path, FeeRates& rates, int first_arg = 1);
bool normalise_quote(QuoteRecord& quote, const replay::ReplayScales& scales, uint64_t records);

struct Trade {
    uint64_t btc_units = 0, eth_units = 0;
    Wide spent = 0, received = 0, fees = 0;
    bool btc_limit = false, cross_limit = false, eth_limit = false;
};

struct Evaluation {
    Wide cost, proceeds;
    Trade trade;
    bool positive() const;
    bool filled() const;
};

struct Route {
    bool reverse = false;
    std::array<Level, 3> levels{};
    uint64_t fills = 0, positive_quotes = 0;
    Wide net_profit = 0;

    const char* name() const;
    void update(const QuoteRecord& q);
    Evaluation detect(const FeeRates& rates);
};
