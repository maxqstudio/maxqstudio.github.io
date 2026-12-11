"""Retailer adapter registry for Pretio daily highlights crawler."""
from __future__ import annotations

from .de_aldi_nord import DeAldiNordAdapter
from .id_guardian import IdGuardianAdapter
from .id_tiptop import IdTipTopAdapter  # noqa: F401  (kept; see DISABLED_ADAPTERS)
from .lidl_schwarz import make_ch_lidl_adapter, make_rs_lidl_adapter

ALL_ADAPTERS = [
    IdGuardianAdapter(),
    DeAldiNordAdapter(),
    make_ch_lidl_adapter(),
    make_rs_lidl_adapter(),
]

# Adapters whose code and tests stay in the repo but which the scheduled crawl
# does not run. Re-enable one by putting its instance back into ALL_ADAPTERS
# and deleting its entry here. Existing feed items from a disabled adapter are
# kept until their own valid_until passes.
DISABLED_ADAPTERS = {
    "id_tiptop": (
        "TIP TOP answers HTTP 403 to GitHub-hosted runners "
        "(every scheduled run since 2026-12-07)."
    ),
}
