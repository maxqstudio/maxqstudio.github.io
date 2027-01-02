"""Retailer adapter registry for Pretio daily highlights crawler."""
from __future__ import annotations

from .cl_super10 import ClSuper10Adapter
from .cl_santaisabel import ClSantaIsabelAdapter
from .cl_ohiggins import ClOhigginsAdapter
from .de_aldi_nord import DeAldiNordAdapter
from .de_lidl import DeLidlAdapter
from .es_bioshi import EsBioshiAdapter
from .es_tienda_porcelana import EsTiendaPorcelanaAdapter
from .ec_tia import EcTiaAdapter
from .ec_la_victoria import EcLaVictoriaAdapter
from .pf_tahiti_pas_cher import PfTahitiPasCherAdapter
from .my_cyk_penang import MyCykPenangAdapter
from .my_exhealth import MyExHealthAdapter
from .my_furniture_direct import MyFurnitureDirectAdapter
from .mm_myzaay import MmMyzaayAdapter
from .iq_home1raq import IqHome1raqAdapter
from .iq_mazmoon import IqMazmoonAdapter
from .tr_lezzetkapimda import TrLezzetkapimdaAdapter
from .py_farmacenter import PyFarmacenterAdapter
from .py_electrojet import PyElectrojetAdapter
from .py_innogar import PyInnogarAdapter
from .ph_iloilo import PhIloiloAdapter
from .ph_mandaue_foam import PhMandaueFoamAdapter
from .pt_continente import PtContinenteAdapter
from .ph_southstar import PhSouthstarAdapter
from .sg_straits_market import SgStraitsMarketAdapter
from .ae_anvve import AeAnvveAdapter
from .ae_tamayuz import AeTamayuzAdapter
from .ae_organic_foods import AeOrganicFoodsAdapter
from .pl_uchowanca import PlUchowancaAdapter
from .pl_wasag import PlWasagAdapter
from .pl_dht import PlDhtAdapter
from .pl_gusto import PlGustoAdapter
from .pl_groszekdt import PlGroszekdtAdapter
from .it_nonpesa import ItNonpesaAdapter
from .pl_magia_kuchni import PlMagiaKuchniAdapter
from .ro_zed import RoZedAdapter
from .ro_lorimer import RoLorimerAdapter
from .na_beares import NaBearesAdapter
from .na_highway_importers import NaHighwayImportersAdapter
from .na_luxuryliving import NaLuxuryLivingAdapter
from .eg_lmtd import EgLmtdAdapter
from .in_moms_harvest import InMomsHarvestAdapter
from .in_naki_store import InNakiStoreAdapter
from .in_akkadi_roots import InAkkadiRootsAdapter
from .pe_metro import PeMetroAdapter
from .co_mytienda import CoMytiendaAdapter
from .co_olimpica import CoOlimpicaAdapter
from .za_looters import ZaLootersAdapter
from .za_exclusively_food import ZaExclusivelyFoodAdapter
from .id_guardian import IdGuardianAdapter
from .id_dadalala import IdDadalalaAdapter
from .id_arumah import IdArumahAdapter
from .id_tiptop import IdTipTopAdapter
from .rs_biospajz import RsBiospajzAdapter
from .rs_bioline import RsBiolineAdapter
from .us_micasa import UsMiCasaAdapter
from .us_whole_natural import UsWholeNaturalAdapter
from .ch_mahler import ChMahlerAdapter
from .ch_aredo import ChAredoAdapter
from .tr_guzel import TrGuzelAdapter
from .lidl_schwarz import make_ch_lidl_adapter, make_rs_lidl_adapter

ALL_ADAPTERS = [
    IdGuardianAdapter(),
    IdDadalalaAdapter(),
    IdArumahAdapter(),
    IdTipTopAdapter(),
    DeAldiNordAdapter(),
    DeLidlAdapter(),
    ClSuper10Adapter(),
    ClSantaIsabelAdapter(),
    ClOhigginsAdapter(),
    EsBioshiAdapter(),
    EsTiendaPorcelanaAdapter(),
    EcTiaAdapter(),
    EcLaVictoriaAdapter(),
    PfTahitiPasCherAdapter(),
    MyCykPenangAdapter(),
    MyExHealthAdapter(),
    MyFurnitureDirectAdapter(),
    MmMyzaayAdapter(),
    IqHome1raqAdapter(),
    IqMazmoonAdapter(),
    TrLezzetkapimdaAdapter(),
    PyFarmacenterAdapter(),
    PyElectrojetAdapter(),
    PyInnogarAdapter(),
    PhIloiloAdapter(),
    PhMandaueFoamAdapter(),
    PtContinenteAdapter(),
    PhSouthstarAdapter(),
    SgStraitsMarketAdapter(),
    AeAnvveAdapter(),
    AeTamayuzAdapter(),
    AeOrganicFoodsAdapter(),
    PlUchowancaAdapter(),
    PlWasagAdapter(),
    PlDhtAdapter(),
    PlGustoAdapter(),
    PlGroszekdtAdapter(),
    ItNonpesaAdapter(),
    PlMagiaKuchniAdapter(),
    RoZedAdapter(),
    RoLorimerAdapter(),
    NaBearesAdapter(),
    NaHighwayImportersAdapter(),
    NaLuxuryLivingAdapter(),
    EgLmtdAdapter(),
    InAkkadiRootsAdapter(),
    InMomsHarvestAdapter(),
    InNakiStoreAdapter(),
    PeMetroAdapter(),
    CoMytiendaAdapter(),
    CoOlimpicaAdapter(),
    ZaExclusivelyFoodAdapter(),
    ZaLootersAdapter(),
    make_ch_lidl_adapter(),
    make_rs_lidl_adapter(),
    RsBiospajzAdapter(),
    RsBiolineAdapter(),
    UsMiCasaAdapter(),
    UsWholeNaturalAdapter(),
    ChMahlerAdapter(),
    ChAredoAdapter(),
    TrGuzelAdapter(),
]

# Adapters whose code and tests stay in the repo but which the scheduled crawl
# does not run. Re-enable one by putting its instance back into ALL_ADAPTERS
# and deleting its entry here. Existing feed items from a disabled adapter are
# kept until their own validity or observed-at freshness expires.
DISABLED_ADAPTERS = {
    "ph_global_pacific": "Retailer agents.md requires Web Bot Auth for hosted/server agent requests, including public HTML. No compliant integration configured; preserve catalog and parser.",
    "py_xmarket": "Retailer agents.md requires Web Bot Auth for hosted/server agent requests, including public HTML. No compliant integration configured; preserve catalog and parser.",
    "iq_cosmeticca": "Retailer agent-access guidance now requires Web Bot Auth for hosted automated agent requests; no authenticated integration configured. Retain catalog and offline parser until compliant access is available.",
}
