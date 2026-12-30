"""Offline-only shadow telemetry. No transport or account dependency."""
from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
from time import monotonic_ns

from .native_volumes import NativeVolumes
from dynamic_market_scanner_shadow_v01.realtime_expanded_shadow import RealtimeExpandedShadow

FIELDS = ("board", "disposition", "total_buy_volume", "total_sell_volume", "cumulative_volume")
FILES = ("native_volumes.py", "main.py", "quote_health.py", "collector.py", "session_analysis.py",
         "g4_probe.py", "g4_audit.py", "collector_main.py", "auto_runner.py", "g4_disposition.py",
         "../dynamic_market_scanner_shadow_v01/realtime_expanded_shadow.py")


def clock():
    return monotonic_ns(), datetime.now(timezone.utc).isoformat(timespec="microseconds")


def volume(value, name):
    raw = str(getattr(value, name, ""))
    return int(raw) if raw.isascii() and raw.isdecimal() else None


class Recording:
    clock = staticmethod(clock)

    def __init__(self, notices):
        self.native = NativeVolumes()
        self.notices = notices
        self.tags = {}
        self.counts = Counter()
        self.observed = Counter()
        self.last = 0
        self.code = {f: sha256((Path(__file__).parent / f).read_bytes()).hexdigest()
                     for f in FILES}
        self.identity = sha256(json.dumps(self.code, sort_keys=True).encode()).hexdigest()

    def fields(self, value, payload, stock, entry):
        self.counts["callbacks"] += 1
        seq = self.counts["callbacks"]
        try:
            if entry[0] < self.last:
                self.counts["callback_regressions"] += 1
            self.last = max(entry[0], self.last)
            market = str(value.MarketType).split(".")[-1]
            venue = {"TWSE": "TWSE", "TWSEODD": "TWSE", "TWOTC": "TPEX", "TWOTCODD": "TPEX"}.get(market)
            board = ("ODD" if market.endswith("ODD") else "REGULAR") if venue else "UNKNOWN"
            key = venue, stock
            if key not in self.tags:
                receipt = self.notices.get(venue, {})
                tag = "UNKNOWN"
                if receipt.get("status") == "OK" and stock not in receipt["unknown"]:
                    tag = "YES" if any(x[0] == stock for x in receipt["active"]) else "NO"
                self.tags[key] = tag
            row = dict(callback_seq=seq, callback_monotonic_ns=entry[0], callback_utc=entry[1],
                       sdk_market=market, board=board, disposition=self.tags[key],
                       total_buy_volume=volume(value, "TotalBuyVol"),
                       total_sell_volume=volume(value, "TotalSellVol"),
                       cumulative_volume=volume(value, "TotalVol"))
            self.native.attach(row, market, stock, entry[0])
            # Never promote observed sums to independent exchange totals.
            tick = payload["event_type"] == "STOCK_TICK"
            if tick and payload["tick_type"] == "0" and payload["deal_volume"].isdigit():
                self.observed[market, stock] += int(payload["deal_volume"])
                row["observed_tick_sum"] = self.observed[market, stock]
            elif not tick and payload.get("index_flag") == "IndexFlag50":
                for side in ("buy", "sell"):
                    levels = payload[side+"_volumes"]
                    if len(levels) == 5 and all(x.isdigit() for x in levels):
                        row["depth5_"+side+"_sum"] = sum(map(int, levels))
            for name in FIELDS:
                if name in ("total_buy_volume", "total_sell_volume") and tick:
                    continue
                if name == "cumulative_volume" and not tick:
                    continue
                self.counts[name+"_expected"] += 1
                if row[name] not in ("UNKNOWN", None):
                    self.counts[name] += 1
                elif name in ("cumulative_volume","total_buy_volume","total_sell_volume"):
                    prior = self.native.latest.get((market, stock), {}).get(name)
                    reason = "FUTURE_ASOF" if prior and prior[0] > entry[0] else "NO_PRIOR_UPDATE"
                    self.native.missing[name+"_"+reason] += 1
            return row
        except Exception:
            self.counts["field_errors"] += 1
            return {name: None for name in FIELDS}

    def seal(self, folder):
        path = folder / "g4_recording.json"
        with path.open("x") as stream:
            json.dump(dict(run=folder.name, code=self.code, code_sha256=self.identity,
                           counts=self.counts, native=self.native.evidence(), notices=self.notices, clock_offset_ms=None),
                      stream, sort_keys=True)
        return path


class InstrumentedShadow(RealtimeExpandedShadow):
    """Only the scheduled observer uses this subclass. The live engine never does."""
    def __init__(self, recording, manual_review_callback=None):
        super().__init__(manual_review_callback=manual_review_callback)
        self.recording = recording
        self.traces = []
        self.stats = Counter()
        self.previous = {}
        self.selection_id = None

    def offer(self, kind, event):
        return super().offer(kind, dict(event, _queued=clock()))

    def _process(self, kind, event):
        self.dequeue = clock()
        self.current = event
        seq = event.get("callback_seq", 0)
        previous = self.previous.get(kind, 0)
        if not seq:
            self.stats["missing"] += 1
        elif seq <= previous:
            self.stats["duplicate" if seq == previous else "reversed"] += 1
        self.previous[kind] = max(previous, seq)
        return super()._process(kind, event)

    def _decide(self, decision):
        self.evaluation = clock()
        self.trigger = self.evaluation
        self.grid = decision.isoformat()
        return super()._decide(decision)

    def _check_continuation(self, decision):
        if self._selected and self._continuation is None and decision >= self._selected["continuation_due_at"]:
            self.trigger = clock()
        return super()._check_continuation(decision)

    def _write(self, event, **details):
        if event == "CALLBACK_RECEIVE_TIME_REGRESSION":
            self.stats["receive_regressions"] += 1
        if not self._restoring_history and event in {"CANDIDATE_SEEN", "SHADOW_SIGNAL_SELECTED", "THREE_MINUTE_CONTINUATION",
                     "CANDIDATE_REJECTED_RELATIVE_STRENGTH", "CANDIDATE_DEFERRED_ACTIVE_CONTINUATION"}:
            try:
                self._trace(event, details)
            except Exception:
                self.stats["trace_errors"] += 1
        super()._write(event, **details)

    def _trace(self, stage, details):
        done = clock()
        order = None
        mature = stage == "THREE_MINUTE_CONTINUATION"
        if mature and not self.selection_id:
            self.stats["unmatched_selection"] += 1
        if mature and details.get("manual_review_ready"):
            begin = clock()
            order = dict(symbol=details["stock_id"], side="BUY",
                         shares=int(details["manual_reference_quantity"]),
                         limit=float(details["manual_entry_reference_price"]), mode="SHADOW_ONLY")
            if order["shares"] <= 0 or order["shares"] % 1000 or not order["limit"] > 0:
                raise ValueError("invalid simulation")
            assembled = clock()
            planned = clock()
            boundary = clock()  # terminal marker only, no transport
        event = self.current
        seq = event["callback_seq"]
        points = dict(callback=(event["callback_monotonic_ns"], event["callback_utc"]),
                      enqueue=event["_queued"], dequeue=self.dequeue,
                      evaluation_start=self.evaluation, trigger=self.trigger, decision=done)
        if order:
            points.update(assembly_start=begin, assembly_end=assembled,
                          planned_send=planned, mock_boundary=boundary)
        if any(a[0] > b[0] for a, b in zip(points.values(), list(points.values())[1:])):
            self.stats["clock_errors"] += 1
        trace_id = f"{self._run_id}:{seq}:{self.grid}:{details['stock_id']}:{stage}"
        if stage == "SHADOW_SIGNAL_SELECTED":
            self.selection_id = trace_id
        reason = details.get("gate_reason")
        if stage == "CANDIDATE_REJECTED_RELATIVE_STRENGTH":
            reason = "RELATIVE_STRENGTH_BELOW_THRESHOLD"
        elif mature:
            reason = details.get("status") if order else "NOT_READY_" + str(details.get("status"))
        self.traces.append(dict(run=self._run_id, trace_id=trace_id, stage=stage,
                                code_sha256=self.recording.identity, grid=self.grid,
                                selection_id=self.selection_id if mature else None,
                                callback_seq=seq, driver=event["stock_id"], symbol=details["stock_id"],
                                exchange_time=event.get("quote_time"), points=points, mock=order,
                                reason=reason))

    def close(self, **kwargs):
        paths = super().close(**kwargs)
        if paths and not self._thread.is_alive():
            try:
                path = self._run_dir / "g4_traces.json"
                with path.open("x") as stream:
                    json.dump(dict(stats=self.stats, traces=self.traces), stream)
                paths.append(path)
            except Exception:
                self.recording.counts["trace_write_errors"] += 1
        return paths
