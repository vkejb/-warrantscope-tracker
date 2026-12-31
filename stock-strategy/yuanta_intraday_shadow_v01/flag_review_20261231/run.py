"""One sealed session. Validate aggregate evidence without broker access."""
import json
import sys
from pathlib import Path

from cost_model_v01.evidence import ROOT, digest
from cost_model_v01.run import archived, RUNS
from cost_model_v01.settlement_pending_v1.artifacts import publish
from yuanta_intraday_shadow_v01.main import DEFAULT_VENDOR_DIR, _load_api
from yuanta_intraday_shadow_v01.native_volumes import FLAGS, NativeVolumes

SESSION = '20261231T005005.171977Z_b01ccbc3'
# Only codes reviewed against the local IO specifications for this session.
REVIEWED = {0, 1, 2, 22, 28, 29, 48, 240, 241, 242, 254}


def require(condition):
    if not condition:
        raise ValueError('Evidence inconsistent or unreviewed; do not infer source absence')


def metadata():
    _load_api(DEFAULT_VENDOR_DIR)
    import System
    import YuantaOneAPI as sdk

    enum = sdk.enumQuoteIndexType
    codes = {str(v): int(v) for v in System.Enum.GetValues(enum)}
    # Synthetic SDK objects only. This does not establish field availability.
    probe = NativeVolumes()
    for code, label in zip((17, 19, 10), FLAGS):
        require(codes[label] == code)
        for model in (sdk.WatchListResult, sdk.WatchListAllResult):
            event = model()
            event.StkCode, event.MarketType = '2330', sdk.enumMarketType.TWSE
            event.IndexFlag, event.Value = getattr(enum, label), float(code)
            probe.receive(event, (1, ''))
    require(probe.counts == dict.fromkeys(FLAGS.values(), 2))
    require(probe.latest['TWSE', '2330'] == {
        'total_buy_volume': (1, 17), 'total_sell_volume': (1, 19), 'cumulative_volume': (1, 10)})
    return codes


def review(rec, codes):
    native, counts = rec['native'], rec['counts']
    freq, events = native['index_flag_counts'], native['counts']
    require(native['source'] == 'SubscribeWatchlistAll' and native['flags'] == FLAGS)
    require(all(type(n) is int and n > 0 for n in freq.values()))
    require({codes.get(k) for k in freq} == REVIEWED)
    require(not events.get('invalid') and not events.get('subscription_failures'))
    require(events['requested_batches'] == events['submitted_batches'] == len(native['batches']) == 2)
    require(all(b['symbols_observed'] == b['size'] for b in native['batches']))
    require(freq['IndexFlag29'] == events['cumulative_volume'])
    rates = {}
    for field in FLAGS.values():
        n, total = counts.get(field, 0), counts[field+'_expected']
        require(0 <= n <= total and total > 0)
        require(native['missing_rows'][field+'_NO_PRIOR_UPDATE'] == total-n)
        if field != 'cumulative_volume':
            require(n == 0 and not events.get(field))
        rates[field] = n/total
    return rates


def run(destination):
    daily = ROOT/'daily_reports/2026-12-31.json'
    folder = RUNS/SESSION
    sources = [daily, ROOT/'cost_model_v01/run.py', Path(__file__).resolve().parents[1]/'native_volumes.py']
    manifest = archived(folder, ['g4_recording.json'], sources)
    rec = json.loads((folder/'g4_recording.json').read_text())
    day = json.loads(daily.read_text())
    require(rec['run'] == manifest['run_id'] == SESSION and day['status'] == 'FULL_SESSION')
    require(day['source_manifest_sha256'] == manifest['manifest_hash'] and day['zero_orders'])
    codes = metadata()
    rates = review(rec, codes)
    require(all(day['coverage'][k] == v for k,v in rates.items()))
    freq = rec['native']['index_flag_counts']
    rows = [dict(flag=k, count=freq[k]) for k in sorted(freq, key=codes.get)]
    files = ['YuantaSparkAPI.dll'] + [f'IO_Doc/{name}_IO_Spec.doc' for name in
                                      ('SubscribeWatchlistAll', 'SubscribeWatchlist', 'GetWatchListAll')]
    summary = dict(date=day['date'], diagnosis='C_NO_TOTAL_FLAGS_THIS_SESSION', status='NOT_READY',
                   coverage=rates, counts=rec['counts'], invalid=0, index_flag_counts=freq,
                   sdk_sha256={f:digest(Path(DEFAULT_VENDOR_DIR)/f) for f in files})
    c = rec['counts']
    report = f"""# 2026-12-31｜C：本場 WatchlistAll 未推送總買、總賣
兩批均到齊，17／19 各 0，invalid 0。旗標在對映與數值檢查前計數。22 為第一檔，28 為價格，29 為成交資訊，無其他總委託量旗標。
總買 0/{c['total_buy_volume_expected']}、總賣 0/{c['total_sell_volume_expected']}，累計 {c['cumulative_volume']}/{c['cumulative_volume_expected']}（{rates['cumulative_volume']:.3%}）。G1 0/5，P0 NOT_READY。
建議另驗 SubscribeWatchlist 指定 17／19，GetWatchListAll 快照交叉核對。未切換來源或放寬門檻。

|實收旗標（{len(rows)} 種）|次數（共 {sum(freq.values())}）|
|---|---:|
"""
    report += ''.join(f"|{r['flag']}|{r['count']}|\n" for r in rows)
    publish(destination, __package__, sources, rows, summary, report)


if __name__ == '__main__':
    run(sys.argv[1])
