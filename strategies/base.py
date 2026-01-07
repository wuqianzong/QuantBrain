from abc import ABC, abstractmethod

class BaseStrategy(ABC):
    def __init__(self, model_path=None, threshold=0.5, config=None):
        """
        Base Strategy Interface.
        :param model_path: Path to .json brain
        :param threshold: Decision boundary (e.g., 0.70)
        :param config: Dict containing strategy-specific settings (TF, Multipliers, etc.)
        """
        self.model_path = model_path
        self.threshold = threshold
        self.config = config if config else {}
        self.model = None
        
        # Only load model if path is provided (allows instantiation for Training Mode)
        if self.model_path:
            self.load_model()

    @abstractmethod
    def load_model(self):
        pass

    @abstractmethod
    def extract_features(self, trade_event):
        """
        Convert raw JSON snapshots into a Feature Vector.
        Must return: (features_dict, direction, anchor_price, anchor_atr)
        """
        pass