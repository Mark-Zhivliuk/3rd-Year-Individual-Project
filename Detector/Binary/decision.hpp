#pragma once

#include <cstddef>
#include <iosfwd>
#include <type_traits>
#include "../Shared/detector.hpp"

namespace binary {

// One record per eligible quote, in input order. Little endian, Python <QIHH.
enum class Status : std::uint16_t { no_edge = 0, rejected = 1, fill = 2 };

struct Decision {
    std::uint64_t sequence;
    std::uint32_t connection;
    Status forward;  // USD -> BTC -> ETH -> USD
    Status reverse;  // USD -> ETH -> BTC -> USD
};
static_assert(std::is_trivially_copyable_v<Decision> && sizeof(Decision) == 16);
static_assert(offsetof(Decision, sequence) == 0 && offsetof(Decision, connection) == 8 &&
              offsetof(Decision, forward) == 12 && offsetof(Decision, reverse) == 14);

Decision evaluate(std::array<Route, 2>& routes, const QuoteRecord& q, const FeeRates& fees);
void write(std::ostream& stream, const Decision& decision);

}  // namespace binary
