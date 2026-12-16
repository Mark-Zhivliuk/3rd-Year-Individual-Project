"""Reconstruct previously used size and test each original decision in isolation."""
from functools import cache
import numpy as np
from replay import DATA, ROUTES, fills, quotes, windows


@cache
def lifetimes():
    q, w, f = quotes(), windows(), fills().copy()
    times = q["ns"].astype(np.int64)
    ends = w.set_index("start_sequence").end_sequence
    if not w.closed_by.eq("edge_closed").all():
        raise ValueError("Survival analysis requires complete windows for this capture.")
    f["edge_us"] = (times[ends.loc[f.window_start].to_numpy()-1] - times[f.sequence-1])/1000
    f["support_us"] = np.nan
    f["trigger"] = "First fill"
    for direction in ROUTES:
        # Track exactly the side consumed by this direction on each market.
        bid = (q["pair"] == 2) == (direction == ROUTES[0])
        prices = np.where(bid, q["bid"], q["ask"]).astype(np.int64)
        sizes = np.where(bid, q["bid_qty"], q["ask_qty"]).astype(np.int64)
        market = q["pair"]
        display, used, price = [0]*3, [0]*3, [0]*3
        cols = ["sequence", "repeat", "btc_to_trade", "eth_to_trade"]
        matching = f.loc[f["direction"].eq(direction), cols]
        trades = {seq - 1: (idx, repeat, btc, eth)
                  for idx, seq, repeat, btc, eth in matching.itertuples(name=None)}
        for i, (pair, p, qty) in enumerate(zip(market, prices, sizes)):
            changed = p != price[pair]
            grew = qty > display[pair]
            used[pair] = 0 if changed else min(used[pair], qty)
            display[pair], price[pair] = qty, p
            if i not in trades:
                continue
            idx, repeat, btc, eth = trades[i]
            if repeat:
                if not changed and not grew:
                    raise ValueError(f"Unexpected repeat trigger at sequence {i+1}")
                f.at[idx, "trigger"] = "Price changed" if changed else "Size increased"
            amounts = [round(x*1e8) for x in (btc, eth, eth)]
            required = [u+a for u,a in zip(used, amounts)]
            if any(d < a for d,a in zip(display, required)):
                raise ValueError(f"Consumed more size than displayed at sequence {i+1}")
            # Freeze prior debits. The first price change (even favourable) or
            # insufficient quantity ends continuous support for this exact fill.
            for j in range(i+1, len(q)):
                k = market[j]
                if prices[j] != price[k] or sizes[j] < required[k]:
                    f.at[idx, "support_us"] = (times[j]-times[i])/1000
                    break
            used = required
    if f.support_us.isna().any() or (f.support_us > f.edge_us).any():
        raise ValueError("Missing or inconsistent survival times")
    f.loc[:, ["sequence","direction","trigger","edge_us","support_us"]].to_csv(DATA/"survival.csv",index=False)
    return f
