import unittest
from types import SimpleNamespace

from yuanta_intraday_shadow_v01.flag_review_20261231.run import review
from yuanta_intraday_shadow_v01.native_volumes import FLAGS, NativeVolumes


class FlagReviewTests(unittest.TestCase):
    def test_histogram_precedes_validation(self):
        probe = NativeVolumes()
        for flag in (17, 19, 'IndexFlag22', 'IndexFlag28', 'IndexFlag29'):
            obj = SimpleNamespace(IndexFlag=flag, StkCode='2330', MarketType='TWSE',
                                  Value=-1, IndexFlag_22=SimpleNamespace(BuyVol=4, SellVol=5),
                                  IndexFlag_29=SimpleNamespace(TotalVol=123))
            probe.receive(obj, (5, ''))
        self.assertEqual(probe.counts['invalid'], 2)
        self.assertEqual(probe.flag_counts, dict.fromkeys(
            ['17','19','IndexFlag22','IndexFlag28','IndexFlag29'], 1))
        self.assertEqual(probe.latest['TWSE','2330'], {'cumulative_volume': (5,123)})

    def test_absence_requires_complete_review(self):
        codes = dict(zip('開盤 最高 最低 IndexFlag22 IndexFlag28 IndexFlag29 瞬間價格趨勢 交易狀態 試撮價 試撮量 開盤參考價'.split(),
                         (0,1,2,22,28,29,48,240,241,242,254)))
        freq = dict.fromkeys(codes, 1)
        events = dict(requested_batches=2, submitted_batches=2, cumulative_volume=1)
        native = dict(source='SubscribeWatchlistAll', flags=FLAGS, counts=events,
                      batches=[dict(symbols_observed=1, size=1)]*2, index_flag_counts=freq,
                      missing_rows=dict(total_buy_volume_NO_PRIOR_UPDATE=8,
                                        total_sell_volume_NO_PRIOR_UPDATE=8,
                                        cumulative_volume_NO_PRIOR_UPDATE=1))
        counts = dict(cumulative_volume_expected=101, cumulative_volume=100,
                      total_buy_volume_expected=8, total_sell_volume_expected=8)
        rec = dict(native=native, counts=counts)
        self.assertEqual(review(rec, codes), dict(total_buy_volume=0, total_sell_volume=0,
                                                   cumulative_volume=100/101))
        for extra in ('17', '委託賣出總口數', 'UNKNOWN'):
            freq[extra] = 1
            with self.assertRaises(ValueError):
                review(rec, codes)
            del freq[extra]
        events['invalid'] = 1
        with self.assertRaises(ValueError):
            review(rec, codes)
