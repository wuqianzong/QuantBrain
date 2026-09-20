import unittest
import pandas as pd
from research.oanda_rule_based.next_research_data import features


class FeatureTiming(unittest.TestCase):
    def test_current_observation_is_excluded_from_reference(self):
        index=pd.date_range('2024-01-01',periods=30,freq='D',tz='UTC')
        bid=pd.DataFrame({'close':1.,'volume':100.},index=index)
        ask=pd.DataFrame({'close':1.0001},index=index)
        bid.loc[index[-1],'volume']=1000
        self.assertAlmostEqual(features(bid,ask).activity.iloc[-1],10.)

    def test_future_changes_do_not_change_past_features(self):
        index=pd.date_range('2024-01-01',periods=40,freq='D',tz='UTC')
        bid=pd.DataFrame({'close':1.,'volume':100.},index=index)
        ask=pd.DataFrame({'close':1.0001},index=index)
        original=features(bid,ask)
        bid.iloc[30:,bid.columns.get_loc('volume')]=10000
        ask.iloc[30:,0]=1.01
        pd.testing.assert_frame_equal(original.iloc[:30],features(bid,ask).iloc[:30])

    def test_missing_ask_does_not_invent_liquidity(self):
        index=pd.date_range('2024-01-01',periods=30,freq='D',tz='UTC')
        bid=pd.DataFrame({'close':1.,'volume':100.},index=index)
        ask=pd.DataFrame({'close':1.0001},index=index[:-1])
        self.assertTrue(pd.isna(features(bid,ask).spread_relative.iloc[-1]))


if __name__=='__main__':unittest.main()
