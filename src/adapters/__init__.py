"""Dependency-free EternityX client for Python 3.9 or newer."""

from .eternityx import EternityX
from .eternityx.client import HandoffError

__all__ = ["EternityX", "HandoffError"]
