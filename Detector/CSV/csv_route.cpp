#include "csv_route.hpp"

#include <iomanip>
#include <iostream>

double EdgeWindow::duration_ms() const {
    return (end_ns - start_ns) / 1e6;
}

void CsvRoute::close_window(const QuoteRecord& q, const char* reason) {
    if (!in_window) return;
    current.end_sequence = q.sequence;
    current.end_ns = q.receive_monotonic;
    current.closed_by = reason;
    windows.push_back(current);
    in_window = false;
}

void CsvRoute::evaluate(const QuoteRecord& q, const FeeRates& rates, bool write_csv) {
    const uint64_t sequence = q.sequence;
    const auto result = detect(rates);
    const auto& trade = result.trade;
    const Wide cost = result.cost, proceeds = result.proceeds;
    const bool positive = result.positive(), fill = result.filled();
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
