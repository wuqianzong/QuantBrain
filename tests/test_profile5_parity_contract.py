from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

from quantbrain.services.oanda_trader import OandaTraderSettings
from quantbrain.market.indicators import METATRADER_INDICATOR_CONTRACT
from quantbrain.strategies.profile5 import (
    PROFILE5_BOLLINGER_DEVIATIONS,
    PROFILE5_BOLLINGER_PERIOD,
    PROFILE5_FEATURE_NAMES,
    PROFILE5_HORIZON_H1_BARS,
    PROFILE5_MODEL_THRESHOLD,
    PROFILE5_STOP_ATR_MULTIPLE,
    PROFILE5_TARGET_ATR_MULTIPLE,
    Profile5Config,
)
from research.oanda_profile5 import pipeline


ROOT = Path(__file__).resolve().parents[1]
MQL_PROFILE5 = (
    ROOT
    / "adapters/mql5/Experts/ForexEA/include/strategies/profile_5_inverter_ai.mqh"
)
METATRADER_MODEL = (
    ROOT / "models/research/test_brain_Profile5_Trend_Phase2_8Features_final.json"
)
METATRADER_TRAINER = ROOT / "research/P5/train_trend_following_engine.py"


class Profile5ParityContractTests(unittest.TestCase):
    def test_oanda_training_uses_runtime_contract_constants(self) -> None:
        self.assertEqual(pipeline.FEATURES, list(PROFILE5_FEATURE_NAMES))
        self.assertEqual(pipeline.STOP_R, PROFILE5_STOP_ATR_MULTIPLE)
        self.assertEqual(pipeline.TARGET_R, PROFILE5_TARGET_ATR_MULTIPLE)
        self.assertEqual(pipeline.HORIZON_H1_BARS, PROFILE5_HORIZON_H1_BARS)
        self.assertEqual(pipeline.MODEL_THRESHOLD, PROFILE5_MODEL_THRESHOLD)
        self.assertEqual(pipeline.HISTORY_BARS, OandaTraderSettings().candle_count)
        self.assertEqual(pipeline.INDICATOR_CONTRACT, METATRADER_INDICATOR_CONTRACT)

    def test_runtime_defaults_match_canonical_profile5_parameters(self) -> None:
        config = Profile5Config()
        self.assertEqual(PROFILE5_BOLLINGER_PERIOD, 20)
        self.assertEqual(PROFILE5_BOLLINGER_DEVIATIONS, 2.0)
        self.assertEqual(config.stop_atr_multiple, 1.5)
        self.assertEqual(config.target_atr_multiple, 2.0)
        self.assertEqual(config.buy_magic, 97383401)
        self.assertEqual(config.sell_magic, 96383401)
        self.assertEqual(PROFILE5_HORIZON_H1_BARS, 48)
        self.assertEqual(PROFILE5_MODEL_THRESHOLD, 0.50)
        self.assertEqual(OandaTraderSettings().poll_seconds, 60.0)

    def test_metatrader_source_retains_shared_entry_and_order_contract(self) -> None:
        source = re.sub(r"\s+", " ", MQL_PROFILE5.read_text(encoding="utf-8-sig"))
        expected_fragments = (
            "openSignal < upperSignal && closeSignal > upperSignal",
            "openSignal > lowerSignal && closeSignal < lowerSignal",
            "profile.request.magic = 97383401",
            "profile.request.magic = 96383401",
            'string strategyID = "prod_brain_trend_002"',
            "inp_P5_ai_probability_floor=0.45",
        )
        for fragment in expected_fragments:
            with self.subTest(fragment=fragment):
                self.assertIn(fragment, source)

    def test_metatrader_model_uses_canonical_feature_schema(self) -> None:
        model = json.loads(METATRADER_MODEL.read_text(encoding="utf-8"))
        feature_names = model["learner"]["feature_names"]
        self.assertEqual(feature_names, list(PROFILE5_FEATURE_NAMES))

    def test_metatrader_scoring_uses_actual_stop_distance(self) -> None:
        source = METATRADER_TRAINER.read_text(encoding="utf-8")
        self.assertRegex(source, r"RISK_UNIT\s*=\s*1\.5")
        self.assertRegex(source, r"REWARD_UNIT\s*=\s*2\.0")

    def test_current_metatrader_h4_risk_exception_stays_explicit(self) -> None:
        source = re.sub(r"\s+", " ", MQL_PROFILE5.read_text(encoding="utf-8-sig"))
        self.assertIn(
            "profile.request.sl = profile.request.price - trendMS.atr[candleBufferCount-1]*1.5",
            source,
        )
        self.assertIn(
            "profile.request.tp = profile.request.price + trendMS.atr[candleBufferCount-1]*2",
            source,
        )


if __name__ == "__main__":
    unittest.main()
