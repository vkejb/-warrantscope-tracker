import unittest

from .run import screen, summarize


class ScreeningTests(unittest.TestCase):
    def setUp(self):
        self.row = dict(day='20261208', market='TWSE', code='1234')
        self.label = dict(date='20261208',market='TWSE',symbol='1234',
                          oddlot_regime='POST',disposition='NO')

    def test_join_rejects_unresolved_inputs(self):
        for labels in ([], [self.label]*2, [dict(self.label,market='TPEX')],
                       [dict(self.label,oddlot_regime='PRE')], [dict(self.label,disposition='UNKNOWN')]):
            with self.assertRaises(ValueError):
                list(screen([self.row],labels))
        with self.assertRaises(ValueError):
            list(screen([self.row]*2,[self.label]))

    def test_perfect_event_match_cannot_substitute_for_board(self):
        rows = [dict(self.row,code=code,**{side+'_'+key:n for side in ('buy','sell')
                for key,n in [('price',1),('paired',1),('equal',1),('greater',0),('1000x',0)]})
                for code in ('1234','1235')]
        labels = [self.label, dict(self.label,symbol='1235',disposition='YES')]
        summary = summarize(rows,list(screen(rows,labels)))
        self.assertEqual(summary['PRE']['diagnostic']['buy']['paired'],0)
        post = summary['POST']
        self.assertEqual(post['diagnostic']['buy']['equal'],1)
        self.assertEqual(post['eligible'],0)
        self.assertEqual(post['official']['TWSE'],'NOT_APPLICABLE')
        self.assertEqual(len(post['fields']),11)
        self.assertTrue(all(f['stock_day_consistency'] is None for f in post['fields'].values()))
