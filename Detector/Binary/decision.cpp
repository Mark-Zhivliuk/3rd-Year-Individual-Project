#include "decision.hpp"

#include <ostream>

namespace binary {

static Status status(const Evaluation& e) {
    if (e.filled()) return Status::fill;
    return e.positive() ? Status::rejected : Status::no_edge;
}

// Each route consumes liquidity exactly once. Classify the exact integer
// comparison before any rounding to the six decimal places in the CSV.
Decision evaluate(std::array<Route, 2>& routes, const QuoteRecord& q,
                  const FeeRates& fees) {
    return {q.sequence, q.connection,
            status(routes[0].detect(fees)), status(routes[1].detect(fees))};
}

void write(std::ostream& stream, const Decision& decision) {
    stream.write(reinterpret_cast<const char*>(&decision), sizeof decision);
}

}  // namespace binary
