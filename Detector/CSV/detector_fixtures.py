"""Synthetic v1 book inputs and cash-flow expectations for the detector tests.

Expected quantities and limiting legs are supplied by each example. All money
calculations here use Decimal in asset units, independently of C++ sizing and fees.
"""
from dataclasses import dataclass
from decimal import Decimal, ROUND_CEILING, localcontext

FORWARD = "USD-BTC-ETH-USD"
REVERSE = "USD-ETH-BTC-USD"
SYMBOLS = ("BTC/USD", "ETH/BTC", "ETH/USD")
PRICE_TICKS = tuple(map(Decimal, ("0.1", "0.000001", "0.01")))
SIDES = {FORWARD: ("ask", "ask", "bid"), REVERSE: ("bid", "bid", "ask")}
ZERO_FEES = ("0", "0", "0")
USD_ATOM = Decimal("1e-16")


@dataclass(frozen=True)
class Quote:
    symbol: str
    bid: Decimal
    ask: Decimal
    bid_qty: Decimal
    ask_qty: Decimal
    connection: int = 1
    kind: str = "snapshot"


def book(route, *, btc="10000", cross="0.05", eth=None, sizes=("1", "1", "1")):
    """Set the three executable sides explicitly and put one lot on each opposite side."""
    if eth is None:
        eth = "510" if route == FORWARD else "490"
    quotes = []
    for symbol, side, price, size, tick in zip(SYMBOLS, SIDES[route], (btc, cross, eth),
                                              sizes, PRICE_TICKS, strict=True):
        price, size = Decimal(price), Decimal(size)
        one_lot = Decimal("0.00000001")
        if side == "bid":
            quotes.append(Quote(symbol, price, price + tick, size, one_lot))
        else:
            quotes.append(Quote(symbol, price - tick, price, one_lot, size))
    return quotes


def cash_flows(route, quotes, btc_size, eth_size, fees):
    """Value pre-funded legs in USD, rounding each leg's fee up to a USD atom."""
    with localcontext() as ctx:
        ctx.prec = 60
        btc_price, cross_price, eth_price = (
            getattr(quote, side) for quote, side in zip(quotes, SIDES[route], strict=True))
        btc_usd = btc_size * btc_price
        cross_usd = eth_size * cross_price * btc_price
        eth_usd = eth_size * eth_price
        spent, received = (btc_usd, eth_usd) if route == FORWARD else (eth_usd, btc_usd)
        charged = sum((amount * Decimal(rate) / 100).quantize(USD_ATOM, rounding=ROUND_CEILING)
                      for amount, rate in zip((btc_usd, cross_usd, eth_usd), fees, strict=True))
        return {"usd_cost": spent, "usd_proceeds": received, "value": received - spent,
                "fees_usd": charged, "net_profit_usd": received - spent - charged}
