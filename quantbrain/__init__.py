"""Broker-neutral runtime components for QuantBrain."""

import logging

__version__ = "0.1.0"

# Library imports stay quiet until a service explicitly configures logging.
logging.getLogger(__name__).addHandler(logging.NullHandler())
