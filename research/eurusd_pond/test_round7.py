import json
import unittest
import numpy as np
import pandas as pd
from .backtest import HERE
from .round7 import encode, immediate, rollout


class AgentTests(unittest.TestCase):
    def setUp(self): self.cfg=json.loads((HERE/'round7.json').read_text())

    def test_future_inputs_do_not_change_earlier_memory(self):
        x=np.random.default_rng(1).normal(size=(2,10,14))
        a=encode(x,'fly_sparse_memory',17,self.cfg)
        x[:,7:]*=10
        b=encode(x,'fly_sparse_memory',17,self.cfg)
        np.testing.assert_array_equal(a[:,:3],b[:,:3])

    def test_sparse_competition_and_ablated_memory(self):
        x=np.random.default_rng(1).normal(size=(2,10,14))
        z=encode(x,'fly_no_memory',17,self.cfg)
        np.testing.assert_array_equal((z!=0).sum(axis=-1),8)
        self.assertEqual(z.shape,(2,6,128))

    def test_flat_has_zero_cost_and_reward(self):
        q=immediate(np.array([[1,2,3,4,5,6,7.]]),np.full((1,7),.01),np.ones(1),0,self.cfg)
        self.assertEqual(q[0,0,0],0.)
        self.assertAlmostEqual(q[0,2,0],-.005)

    def test_last_step_includes_liquidation(self):
        q=immediate(np.ones((1,7)),np.full((1,7),.01),np.ones(1),5,self.cfg)
        self.assertAlmostEqual(q[0,0,1],-.005-.02*.25**2)

    def test_buy_hold_cashflow_matches_bid_ask(self):
        data={'x':np.zeros((1,10,14)),'mid':np.array([[1,1.1,1.2,1.3,1.4,1.5,1.6]]),'fee':np.full((1,7),.01),'atr':np.ones(1)}
        meta=pd.DataFrame({'year':[2022],'block':[1]})
        records,steps=rollout(data,meta,[0],'probe_hold',self.cfg)
        self.assertAlmostEqual(records[0]['pnl_pips'],.25*((1.6-.01)-(1+.01))/.0001)
        self.assertEqual(records[0]['entries'],1)
        self.assertEqual(records[0]['turnover'],.5)


if __name__=='__main__': unittest.main()
