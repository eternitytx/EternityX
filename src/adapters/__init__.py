"""Dependency-free EternityX client for Python 3.9 or newer."""

from .recall import Recall
from .recall.client import HandoffError

EternityX = Recall

__all__ = ["EternityX", "Recall", "HandoffError"]
