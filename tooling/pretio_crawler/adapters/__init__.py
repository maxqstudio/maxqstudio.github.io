"""Retailer adapter registry for Pretio daily highlights crawler."""
from __future__ import annotations

from .de_aldi_nord import DeAldiNordAdapter
from .id_guardian import IdGuardianAdapter
from .id_tiptop import IdTipTopAdapter
from .lidl_schwarz import make_ch_lidl_adapter, make_rs_lidl_adapter

ALL_ADAPTERS = [
    IdGuardianAdapter(),
    IdTipTopAdapter(),
    DeAldiNordAdapter(),
    make_ch_lidl_adapter(),
    make_rs_lidl_adapter(),
]
