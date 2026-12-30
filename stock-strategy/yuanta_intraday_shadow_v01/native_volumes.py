"""Scheduled shadow only. Never infer order totals from visible depth."""
from collections import Counter
from math import isfinite
import re

from expanded_shadow_universe_v01.subscriptions import batches

FLAGS = {"委託買進總口數": "total_buy_volume", "委託賣出總口數": "total_sell_volume",
         "總成交量": "cumulative_volume"}
# Local enumQuoteIndexType metadata. 42/43 are first-level quantities only.
BY_CODE = {"10": "cumulative_volume", "17": "total_buy_volume", "19": "total_sell_volume"}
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
        self.flag_counts = Counter()
        self.batch_log = []
        self.observed = set()
        self.members = []
        self.missing = Counter()

    def reset(self):
        self.generation += 1
        self.latest.clear()

    def subscribe(self, types, items, submit, cleanup):
        """Void is submitted, never proof of delivery. Do not retry ambiguous sends."""
        items = list(items)
        groups = batches(items)
        iterator = iter(subscription_lists(types, items))
        for index, group in enumerate(groups, 1):
            members = {(MARKETS[item.market],item.stock_id) for item in group}
            row = dict(generation=self.generation, batch=index, size=len(group),
                       markets=Counter(item.market for item in group), state="DEGRADED")
            self.batch_log.append(row)
            self.members.append(members)
            self.counts["requested_batches"] += 1
            try:
                request = next(iterator)
                result = submit(request)
                if result is False:
                    row["error"] = "EXPLICIT_FALSE"
                else:
                    cleanup.append(request)
                    row["state"] = "SUBMITTED_VOID" if result is None else "SUBMITTED"
                    self.counts["submitted_batches"] += 1
                    continue
            except Exception as exc:
                row["error"] = type(exc).__name__
            self.counts["subscription_failures"] += 1

    def receive(self, value, entry):
        try:
            flag = str(value.IndexFlag).split(".")[-1]
            # Only the enum label, never the subscription payload.
            label = flag if re.fullmatch(r"[A-Za-z0-9_㐀-鿿]{1,48}", flag) else "UNKNOWN"
            self.flag_counts[label] += 1
            combined = flag in {"IndexFlag29", "29"}
            field = "cumulative_volume" if combined else FLAGS.get(flag, BY_CODE.get(flag))
            if field is None:
                return
            market = str(value.MarketType).split(".")[-1]
            key = (market, str(value.StkCode))
            number = float(value.IndexFlag_29.TotalVol if combined else value.Value)
            if (market not in MARKETS.values() or not isfinite(number)
                    or not number.is_integer() or not 0 <= number < 2**53):
                raise ValueError
            prior = self.latest.setdefault(key, {}).get(field)
            if prior and entry[0] < prior[0]:
                raise ValueError
            self.observed.add((self.generation, key))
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
        audit = []
        for batch, members in zip(self.batch_log, self.members):
            seen = sum((batch["generation"], key) in self.observed for key in members)
            audit.append(dict(batch, symbols_observed=seen,
                              delivery="COMPLETE" if seen == len(members) else "DEGRADED"))
        return dict(index_flag_counts=dict(self.flag_counts), batches=audit, missing_rows=self.missing,
                    source="SubscribeWatchlistAll", flags=FLAGS, counts=self.counts,
                    positive=self.positive, generations=self.generation)
