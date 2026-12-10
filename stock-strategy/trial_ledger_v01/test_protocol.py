import hashlib
import json
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch
from .protocol import now, register, record, status, POWER_N
from cost_model_v01.evidence import write,digest,encode


class ProtocolTests(unittest.TestCase):
    def test_registration_and_terminal(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp)
            start=now()
            calendar=[(start.date()+timedelta(days=i+1)).isoformat() for i in range(40)]
            spec=dict(hypothesis='h',signal_hash='a'*64,cost_hash='b'*64,execution_hash='c'*64,
                      baseline='frozen reference',risk_definition='3500 TWD',calendar=calendar,primary_endpoint='mean_paired_net_R')
            p=base/'spec.json'
            write(p,spec)
            register(base,p,'candidate',1)
            self.assertEqual(POWER_N,88)
            with self.assertRaises(ValueError):
                register(base,p,'alias',2)
            folder=base/'candidate'
            for day in calendar:
                pairs=[-1,-1,-1,-1]
                seal=base/(day+'.seal')
                write(seal,dict(day=day,coverage='FULL_SESSION',spec_hash=digest(p),
                       outcomes_sha256=hashlib.sha256(encode(pairs)).hexdigest(),
                       signal_hash=spec['signal_hash'],cost_hash=spec['cost_hash'],execution_hash=spec['execution_hash'],
                       actual_orders=0,actual_fills=0,broker_order_calls=0))
                row=base/(day+'.json')
                write(row,dict(day=day,coverage='FULL_SESSION',spec_hash=digest(p),seal_hash=digest(seal),paired_R=pairs))
                with patch('trial_ledger_v01.protocol.now',return_value=start+timedelta(days=41)):
                    record(folder,row,seal)
            self.assertEqual(status(folder)['status'],'ELIMINATED')
