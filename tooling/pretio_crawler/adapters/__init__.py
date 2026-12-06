"""Retailer adapter registry for Pretio daily highlights crawler."""
from __future__ import annotations

from .de_aldi_nord import DeAldiNordAdapter
from .id_guardian import IdGuardianAdapter
from .id_tiptop import IdTipTopAdapter

ALL_ADAPTERS = [
    IdGuardianAdapter(),
    IdTipTopAdapter(),
    DeAldiNordAdapter(),
]
