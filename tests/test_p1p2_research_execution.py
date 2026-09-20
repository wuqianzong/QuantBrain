"""Execution invariants for research-only P1/P2 comparisons."""
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock
import numpy as np
import pandas as pd
from quantbrain.domain import Quote, OrderSide
from quantbrain.strategies.rule_based_trend_exits import ManagedPosition, SellProfitTrack
from quantbrain.strategies.rule_based_trend import EntryOrderType
from research.oanda_rule_based.backtest import Pending
from research.oanda_rule_based.next_research import Engine, Spec, custom_decision
from research.oanda_rule_based.next_research_structure import Clock, RiskReference


class ResearchExecutionTests(unittest.TestCase):
    def setUp(self):
        self.t = pd.Timestamp('2020-01-06T00:00:00Z')
        self.d = custom_decision('test', 1, Quote('EUR_USD', str(self.t), 1.1, 1.1002), .002)

    def step(self, e, b, a, signals=None, t=None):
        t = self.t if t is None else t
        e.step(t,t+pd.Timedelta(minutes=5),10,9,np.array(b),np.array(a),None,
               {'original': signals or []},False,1.1,.002)

    def test_market_order_waits_for_next_open(self):
        e=Engine(Spec('test',exit='atr'),.00001)
        self.step(e,[1.1,1.102,1.09,1.1],[1.1002,1.1022,1.0902,1.1002],[self.d])
        self.assertIsNone(e.pos)
        self.assertEqual(e.queued[0],'open')
        self.step(e,[1.101,1.102,1.1,1.101],[1.1012,1.1022,1.1002,1.1012],t=self.t+pd.Timedelta(minutes=5))
        self.assertAlmostEqual(e.pos.entry_price,1.10121)
        self.assertEqual(e.pos.entry_time,self.t+pd.Timedelta(minutes=5))

    def test_sell_limit_requires_bid_touch_and_respects_limit_price(self):
        e=Engine(Spec('test',exit='atr'),.00001)
        d=custom_decision('test',-1,Quote('EUR_USD',str(self.t),1.101,1.1012),.002)
        d=replace(d,order_type=EntryOrderType.LIMIT)
        e.pending=Pending(d,self.t,self.t+pd.Timedelta(days=1),10)
        self.step(e,[1.1,1.1009,1.099,1.1],[1.1002,1.1011,1.0992,1.1002])
        self.assertIsNone(e.pos)
        self.step(e,[1.1,1.101,1.099,1.1],[1.1002,1.1012,1.0992,1.1002])
        self.assertAlmostEqual(e.pos.entry_price,1.101)

    def test_stop_precedes_target_on_ambiguous_bar(self):
        e=Engine(Spec('test',legacy=True),.00001)
        d=replace(self.d,stop_loss=1.099,take_profit=1.102)
        e.open(d,1.1002,self.t,10)
        self.step(e,[1.1,1.103,1.098,1.1],[1.1002,1.1032,1.0982,1.1002])
        self.assertIsNone(e.pos)
        self.assertTrue(e.trades[0]['exit_reason'].startswith('protective_stop'))
        self.assertAlmostEqual(e.trades[0]['exit_price'],1.09899)

    def test_gap_stop_uses_executable_open(self):
        e=Engine(Spec('test',exit='atr'),.00001)
        d=replace(self.d,stop_loss=1.099)
        e.open(d,1.1002,self.t,10)
        self.step(e,[1.095,1.098,1.094,1.096],[1.0952,1.0982,1.0942,1.0962])
        self.assertAlmostEqual(e.trades[0]['exit_price'],1.09499)

    def test_h4_clock_uses_broker_bar_alignment(self):
        family=Mock()
        family.evaluate.return_value='decision'
        clock=Clock(family,240)
        context=SimpleNamespace(trade={'time':'2020-01-06T20:55:00Z'},
                                trend={'time':'2020-01-06T17:00:00Z'})
        self.assertEqual(clock.evaluate(None,context),'decision')
        context.trade={'time':'2020-01-06T21:00:00Z'}
        self.assertIsNone(clock.evaluate(None,context))
        self.assertEqual(family.evaluate.call_count,1)

    def test_m15_clock_ignores_unfinished_interval(self):
        family=Mock()
        clock=Clock(family,15)
        context=SimpleNamespace(trade={'time':'2020-01-06T00:05:00Z'})
        self.assertIsNone(clock.evaluate(None,context))
        family.evaluate.assert_not_called()

    def test_h4_boundary_open_uses_previous_h4_age(self):
        e=Engine(Spec('test',exit='atr'),.00001)
        e.queued=('open',self.d)
        t=pd.Timestamp('2020-01-06T20:55:00Z')
        ctx=SimpleNamespace(trend={'time':'2020-01-06T17:00:00Z'})
        e.step(t,t+pd.Timedelta(minutes=5),10,9,np.array([1.1,1.101,1.099,1.1]),
               np.array([1.1002,1.1012,1.0992,1.1002]),ctx,{'original':[]},False,1.1,.002)
        self.assertEqual(e.pos.entry_h4_index,9)

    def test_resting_stop_precedes_queued_roll(self):
        e=Engine(Spec('test',exit='atr'),.00001)
        e.open(replace(self.d,stop_loss=1.099),1.1002,self.t,10)
        e.queued=('roll',self.d)
        self.step(e,[1.098,1.101,1.097,1.1],[1.0982,1.1012,1.0972,1.1002])
        self.assertIsNone(e.pos)
        self.assertIsNone(e.queued)
        self.assertEqual(len(e.trades),1)
        self.assertEqual(e.trades[0]['exit_reason'],'protective_stop:gap_before_action')

    def test_market_intent_expires_across_missing_quotes(self):
        e=Engine(Spec('test',exit='atr',market_expiry_minutes=5),.00001)
        b=[1.1,1.101,1.099,1.1];a=[1.1002,1.1012,1.0992,1.1002]
        self.step(e,b,a,[self.d])
        self.step(e,b,a,t=self.t+pd.Timedelta(days=2))
        self.assertIsNone(e.pos)
        self.assertIsNone(e.queued)
        self.assertEqual(e.events[0]['event'],'market_intent_expired')

    def test_reference_scaling_keeps_peak_and_current_profit_in_same_units(self):
        engine=SimpleNamespace(mgmt=SimpleNamespace(initial_risk_usd=8.5))
        wrapper=RiskReference(Clock(Mock(),15,True),engine,True)
        p=ManagedPosition('x','EUR_USD',OrderSide.SELL,63834,1.1,1.09,8.5,1.2,1.,2)
        ctx=SimpleNamespace(trade={'time':'2020-01-06T00:05:00Z'},risk_multiplier=1.)
        _,track=wrapper.evaluate(p,ctx,SellProfitTrack())
        self.assertEqual(track.maximum_profit_units,4.25)
        _,track=wrapper.evaluate(replace(p,profit_account_currency=4.25),ctx,track)
        self.assertEqual(track.discount(2.125,1.),.5)


if __name__=='__main__':
    unittest.main()
