import unittest
from types import SimpleNamespace as NS
from tempfile import TemporaryDirectory
from pathlib import Path
from . import export as e


class ExportTests(unittest.TestCase):
    def test_stop(self):
        for mark,code in [(1,13),(1,14),(1,5),(2,1)]:
            feed = object.__new__(e.Feed)
            feed.receive(mark,code,'',None,None)
            with self.assertRaisesRegex(e.Stop,f'SDK_{mark}_{code}'):
                feed.check()

    def test_depth(self):
        side = NS(**{k+str(i):0 for k in ('Price','Vol') for i in range(1,6)})
        _,_,levels = e.book_update(NS(IndexFlag='IndexFlag20',StkCode='032137',IndexFlag_20=side))
        self.assertEqual(levels,[0]*10+['']*10)

    def test_bars(self):
        def bar(t):
            return NS(TimeStamp=NS(ToString=lambda fmt:'day' if fmt.startswith('y') else t),
                      OpenPrice=2,HighPrice=3,LowPrice=1,ClosePrice=2,DealVol=5)
        rows = e.bars([bar('09:02'),bar('09:01'),bar('09:02')],'4916','day')
        self.assertEqual([r[2] for r in rows],['09:01','09:02'])
        self.assertFalse(e.compare(rows,rows[:1])['passed'])
        self.assertTrue(e.compare(rows,[rows[0][:-1]+[10]])['passed'])

    def test_partial(self):
        m = dict(task='A',symbols=['4916','2330'],dates=['day'],rows={},counts={},
                 missing=['4916/day','2330/day'])
        b = NS(TimeStamp=NS(ToString=lambda fmt:'day' if fmt.startswith('y') else '09:01'),
               OpenPrice=2,HighPrice=3,LowPrice=1,ClosePrice=2,DealVol=5)
        def query(task,s,*args):
            if s=='2330':
                raise e.Stop('SDK_1_13')
            return [b]
        with TemporaryDirectory() as d:
            with self.assertRaises(e.Stop):
                e.history(NS(query=query),m,Path(d))
            self.assertEqual(m['missing'],['2330/day'])
            self.assertTrue((Path(d)/'4916.csv').exists())
