from match import *
import gzip


def fee(e, x, lots=1):
    # Inputs are integer cents. 1000 shares per lot.
    a = int(e) * 10 * int(lots)
    z = int(x) * 10 * int(lots)
    return max(20, a * 855 // 1000000) + max(20, z * 855 // 1000000) + z * 15 // 10000


class Tape:
    def __init__(self, b):
        b[:, 1] = np.maximum.accumulate(b[:, 1])
        self.b = b
        self.t = b[:, 1]
        self.g = goodbook(b)
        self.orders = {}

    def mark(self, d, side="left"):
        i = self.t.searchsorted(d, side) - 1
        if i >= 0 and d - self.t[i] <= 3000 and self.g[i]:
            r = self.b[i]
            return (
                (int(r[2]) + int(r[3])) / 2,
                int(r[2]),
                int(r[3]),
                int(r[6]),
                int(r[7]),
            )

    def fill(self, d, side, lots=1):
        key = side, lots
        if key not in self.orders:
            good = self.g & (self.b[:, side + 4] >= lots)
            self.orders[key] = self.b[good][:, [1, side]]
        z = self.orders[key]
        i = z[:, 0].searchsorted(d, "right")
        if i < len(z) and z[i, 0] <= d + 5000:
            return int(z[i, 0]), int(z[i, 1])

    def outcome(self, d, h, delay=0, qty=1, units=1, force=None, account=False):
        end = force if force is not None else d + h * 1000
        if end > END:
            return dict(state="CENSORED")
        a = self.mark(d)
        z = self.mark(end, "right")
        v = {}
        if a:
            v.update(start_mid=a[0] / 100, in_half_bp=(a[2] / a[0] - 1) * 1e4)
        if z:
            v.update(end_mid=z[0] / 100, out_half_bp=(1 - z[1] / z[0]) * 1e4)
        if a and z:
            v["mid_bp"] = (z[0] / a[0] - 1) * 1e4
        entry = self.fill(d + delay, 3, qty * units)
        if not entry or entry[0] >= end:
            return dict(**v, state="NO_ENTRY")
        et, e = entry
        if account and e * 10 * qty > 190000:
            return dict(**v, state="CAP")
        v.update(offer=e / 100, fill_ms=et)
        if a:
            v["in_slip_bp"] = (e - a[2]) * 1e4 / a[0]
        exit_ = self.fill(end + delay, 2, qty * units)
        if not exit_:
            return dict(**v, state="EXIT_UNKNOWN")
        xt, x = exit_
        gross = (x - e) * 10 * qty
        cost = fee(e, x, qty)
        if z:
            v["out_slip_bp"] = (z[1] - x) * 1e4 / z[0]
        return dict(
            **v,
            state="CLOSED",
            bid=x / 100,
            exit_ms=xt,
            gross=gross,
            fee=cost,
            net=gross - cost,
            net_bp=(gross - cost) * 1000 / (e * qty),
        )


def run(job):
    day, pool, *_ = job
    f = C / (day + pool)
    ev = pickle.load((C / "matches.pkl").open("rb"))
    bs = readraw(f, "books")
    tapes = {}
    requests = defaultdict(list)
    accounts = []
    local = defaultdict(list)
    for r in ev.values():
        if r["pool"] != pool:
            continue
        if day == r["date"]:
            local[r["kind"]].append(r)
            requests[r["stock"], r["ms"]].append((r["id"], "event"))
            if "same" in r:
                requests[r["same"], r["ms"]].append((r["id"], "same"))
        if day == r.get("other"):
            requests[r["stock"], r["ms"]].append((r["id"], "other"))

    def tape(s):
        if s not in tapes:
            tapes[s] = Tape(bs[s])
        return tapes[s]

    scored = []
    for (s, d), ids in requests.items():
        b = tape(s)
        values = {(h, lag): b.outcome(d, h, lag) for h in H for lag in DELAYS}
        values[(600, -1)] = b.outcome(d, 600, units=1000)
        scored.append((ids, values))
    for kind in TYPES:
        rows = sorted(
            (x for x in local[kind] if x["ms"] < CUT),
            key=lambda r: (r["ms"], r["stock"]),
        )
        pick = None
        unknown = 0
        for r in rows:
            b = tape(r["stock"])
            m = b.mark(r["ms"])
            if not m:
                unknown += 1
                continue
            qty = 19000 // m[2]
            if qty:
                pick = r
                break
        for lag in DELAYS:
            a = dict(
                date=day,
                pool=pool,
                kind=kind,
                delay=lag,
                events=len(rows),
                missing_before=unknown,
            )
            if pick is None:
                a.update(
                    state="UNKNOWN" if unknown else "ZERO", net=None if unknown else 0
                )
            else:
                d = pick["ms"]
                end = min(d + 600000, CUT)
                a.update(
                    id=pick["id"],
                    stock=pick["stock"],
                    ms=d,
                    planned_exit=end,
                    lots=qty,
                    **b.outcome(d, 600, lag, qty, force=end, account=True),
                )
            accounts.append(a)
    with (f / "score.pkl").open("wb") as fp:
        pickle.dump((scored, accounts), fp)
    print(day, pool, len(scored), flush=True)


if __name__ == "__main__":
    with futures.ProcessPoolExecutor(2) as ex:
        list(ex.map(run, jobs()))
