#pragma once

#include "../Shared/detector.hpp"
#include <vector>

// One continuous period in which a route's gross edge stayed above zero.
struct EdgeWindow {
    uint64_t start_sequence = 0, end_sequence = 0, start_utc_ns = 0;
    uint64_t start_ns = 0, end_ns = 0, quotes = 0;
    long double peak_bps = 0;
    bool sized = false;  // Met the minimum order sizes (zero-fee fill) at least once.
    const char* closed_by = "";
    double duration_ms() const;
};

struct CsvRoute : Route {
    // Edge-window tracking; enabled only on the fee-independent zero-fee scenario.
    bool track_windows = false, in_window = false;
    EdgeWindow current;
    std::vector<EdgeWindow> windows;

    void close_window(const QuoteRecord& q, const char* reason);
    void evaluate(const QuoteRecord& q, const FeeRates& rates, bool write_csv);
};
