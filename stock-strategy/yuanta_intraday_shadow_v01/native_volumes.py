"""Scheduled shadow only. Never infer order totals from visible depth."""
from collections import Counter
from math import isfinite

from expanded_shadow_universe_v01.subscriptions import batches

FLAGS = {"委託買進總口數": "total_buy_volume", "委託賣出總口數": "total_sell_volume",
         "總成交量": "cumulative_volume"}
MARKETS = {"TWSE": "TWSE", "TPEX": "TWOTC"}


def subscription_lists(types, items):
    model = types.get("WatchlistAll")
    if model is None:
        from YuantaOneAPI import WatchlistAll as model
    for group in batches(list(items)):
        batch = types["List"][model]()
        for item in group:
            request = model()
            request.StockCode = item.stock_id
            request.MarketType = getattr(types["Market"], MARKETS[item.market])
            batch.Add(request)
        yield batch


class NativeVolumes:
    def __init__(self):
        self.latest = {}
        self.counts = Counter()
        self.positive = Counter()
        self.generation = 0

    def reset(self):
        self.generation += 1
        self.latest.clear()

    def receive(self, value, entry):
        try:
            flag = str(value.IndexFlag).split(".")[-1]
            if flag != "IndexFlag29" and flag not in FLAGS:
                return
            field = "cumulative_volume" if flag == "IndexFlag29" else FLAGS[flag]
            market = str(value.MarketType).split(".")[-1]
            key = (market, str(value.StkCode))
            number = float(value.IndexFlag_29.TotalVol if flag == "IndexFlag29" else value.Value)
            if (market not in MARKETS.values() or not isfinite(number)
                    or not number.is_integer() or not 0 <= number < 2**53):
                raise ValueError
            prior = self.latest.setdefault(key, {}).get(field)
            if prior and entry[0] < prior[0]:
                raise ValueError
            self.latest[key][field] = (entry[0], int(number))
            self.counts[field] += 1
            if number:
                self.positive[field] += 1
        except (KeyError, AttributeError, TypeError, ValueError, OverflowError):
            self.counts["invalid"] += 1

    def attach(self, row, market, stock, now):
        stamps = {}
        for field, (ns, value) in self.latest.get((market, stock), {}).items():
            if ns <= now and row[field] is None:
                row[field] = value
                stamps[field] = ns
        if stamps:
            row["watchlist_asof_ns"] = stamps
            row["watchlist_generation"] = self.generation

    def evidence(self):
        return dict(source="SubscribeWatchlistAll", flags=FLAGS, counts=self.counts,
                    positive=self.positive, generations=self.generation)
