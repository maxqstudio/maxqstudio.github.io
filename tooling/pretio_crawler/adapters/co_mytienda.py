"""Review previously verified MyTienda Aranjuez promotion cards."""
from __future__ import annotations

import html
import http.cookiejar
import json
import re
from decimal import Decimal
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, build_opener, HTTPCookieProcessor, HTTPRedirectHandler

from ..models import CrawledOffer, utc_now_iso
from .cl_super10 import _image_live

BASE = "https://www.supermercadosmytienda.com"
LISTING = BASE + "/Tienda/Index?SoloPromocion=true"
LOCATION = {'type': 'city',
 'country_code': 'CO',
 'country': 'Colombia',
 'province_code': 'geonames:3689815',
 'province': 'Antioquia',
 'city_code': 'geonames:3674962',
 'city': 'Medellín'}
REVIEWED = {'obs24-my-tienda-co-aranjuez-354': ('YOGUR ZARZAL YOGUS X 150 GR X 6 UNDS (SIXPACK)',
                                     'https://miazurecdn.azureedge.net/imagenes-productos/por-codigo-barras/7703022015504.webp',
                                     'Yogur Zarzal Yogus 150 g × 6 unidades (Aranjuez online)',
                                     '150 g × 6'),
 'obs24-my-tienda-co-aranjuez-94': ('LECHE ZARZAL DESLACTOSADA BOLSA X 900 ML X 6 UNDS (SIXPACK)',
                                    'https://miazurecdn.azureedge.net/imagenes-productos/por-codigo-barras/7703022630035.webp',
                                    'Leche Zarzal Deslactosada 900 ml × 6 unidades (Aranjuez online)',
                                    '900 ml × 6'),
 'obs24-my-tienda-co-aranjuez-92': ('LECHE ZARZAL ENTERA X 900 ML X 6 UNDS (SIXPACK)',
                                    'https://miazurecdn.azureedge.net/imagenes-productos/por-codigo-barras/7703022630011.webp',
                                    'Leche Zarzal Entera 900 ml × 6 unidades (Aranjuez online)',
                                    '900 ml × 6'),
 'obs24-my-tienda-co-aranjuez-23951': ('ARROZ FEDERAL ARTESANO *1000G',
                                       'https://ederstorage.blob.core.windows.net/ederstorage/NoCodeCrud/8/PRODUCTO/23951-a1f36016ce924834b4d105d5ae4a76f6-7709564202372%201000.webp',
                                       'Arroz Federal Artesano 1 kg (Aranjuez online)',
                                       '1 kg'),
 'obs24-my-tienda-co-aranjuez-23949': ('ARROZ FEDERAL ARTESANO *2500G',
                                       'https://ederstorage.blob.core.windows.net/ederstorage/NoCodeCrud/8/PRODUCTO/23949-9373e3a422394fb39c95a0e5064bdb23-7709564202303%202500.webp',
                                       'Arroz Federal Artesano 2.5 kg (Aranjuez online)',
                                       '2.5 kg'),
 'obs24-my-tienda-co-aranjuez-23953': ('ARROZ FEDERAL ARTESANO *500G',
                                       'https://ederstorage.blob.core.windows.net/ederstorage/NoCodeCrud/8/PRODUCTO/23953-7cf6a3a8ad7049f69746d79f39b19b50-7709564202341%20500.webp',
                                       'Arroz Federal Artesano 500 g (Aranjuez online)',
                                       '500 g')}


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _request(opener, url, data=None):
    headers = {"User-Agent": "Mozilla/5.0", "Accept-Encoding": "identity"}
    if data is not None:
        headers.update({"Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
                        "Referer": LISTING, "Origin": BASE, "X-Requested-With": "XMLHttpRequest"})
    req = Request(url, data=None if data is None else urlencode(data).encode(), headers=headers)
    with opener.open(req, timeout=20) as response:
        if response.status != 200 or response.geturl() != url:
            raise ValueError("MyTienda response identity changed")
        raw = response.read(2_500_001)
    if len(raw) > 2_500_000:
        raise ValueError("MyTienda response too large")
    return raw.decode("utf-8")


def _scope(page):
    selected = re.findall(r'<option selected[^>]*data-sede="([^"]+)"[^>]*data-idsede="([^"]+)"[^>]*value="([^"]+)"', page)
    if not selected or any(x != ("MyTienda Aranjuez", "7", "7") for x in selected):
        raise ValueError("MyTienda branch not verified")
    if not re.search(r'soloPromocionInicial:\s*true\s*,', page):
        raise ValueError("MyTienda promo filter not verified")


def _one(pattern, card):
    values = re.findall(pattern, card, re.S)
    if len(values) != 1:
        raise ValueError("MyTienda card structure changed")
    return values[0]


def _image_key(url):
    p = urlsplit(html.unescape(url))
    # Host casing is irrelevant, but path and query must match the reviewed
    # product image exactly; no redirects or other image variants.
    return p.scheme, p.netloc.lower(), p.path, p.query, p.fragment


def _complete_search(data):
    """Prove that a public promotion search returned all matching cards."""
    if not isinstance(data, dict) or not isinstance(data.get("html"), str):
        raise ValueError("MyTienda search schema changed")
    counts = [data.get(key) for key in ("totalResultados", "cantidadPagina", "cantidadAcumulada")]
    if any(type(n) is not int or n < 0 for n in counts) or len(set(counts)) != 1 or data.get("hayMas") is not False:
        raise ValueError("MyTienda incomplete promotion search")
    page = data["html"]
    cards = re.findall(r'<div class="card h-100 product-container border-white product-card-modern"\s+id="pruu([0-9]+)"', page)
    all_ids = re.findall(r'id="pruu([0-9]+)"', page)
    if len(cards) != counts[0] or len(set(cards)) != len(cards) or cards != all_ids:
        raise ValueError("MyTienda result-card count or identity differs")
    return page, set(cards)


def _money(text):
    if not re.fullmatch(r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)", text):
        raise ValueError("MyTienda invalid COP price")
    v = Decimal(text.replace(",", ""))
    if v <= 0:
        raise ValueError("MyTienda invalid COP price")
    return v


class CoMytiendaAdapter:
    name = "co_mytienda"
    country = "CO"
    retailer = "MyTienda"
    catalog_id = "mytienda-co-medellin-promotions"
    max_items = len(REVIEWED)

    def parse(self, page, ident, observed):
        title, image, name, size = REVIEWED[ident]
        sku = ident.rsplit("-", 1)[-1]
        cards = re.split(r'<div class="card h-100 product-container border-white product-card-modern"\s+', page)[1:]
        cards = [c for c in cards if c.startswith('id="pruu'+sku+'"')]
        if len(cards) != 1:
            raise ValueError("MyTienda reviewed card missing or ambiguous")
        card = cards[0]
        if not re.match(r'id="pruu'+sku+r'"\s+data-presentacion="UND"\s+data-perfil-tarjeta="MyTienda"\s+data-agotado=""', card):
            raise ValueError("MyTienda product stock or unit changed")
        actual_title = _one(r'<p class="mb-1 fw-bolder producto-tarjeta-titulo">([^<]+)</p>', card)
        if html.unescape(actual_title).strip() != title:
            raise ValueError("MyTienda product title changed")
        img = _one(r'<img class="mt-2 card-img-top h-50"\s+src="([^"]+)"', card)
        if _image_key(img) != _image_key(image):
            raise ValueError("MyTienda reviewed image changed")
        badge = _one(r'<span class="badge position-absolute text-white bg-warning product-discount-modern"[^>]*>\s*([^<]+)</span>', card)
        if html.unescape(badge).strip() != "Promoción":
            raise ValueError("MyTienda missing promotion badge")
        pct = int(_one(r'<span class="badge position-absolute bg-danger text-white fw-bold"[^>]*>\s*-([0-9]+)%\s*</span>', card))
        n = _money(_one(r'<small class="text-muted">Antes:</small>\s*<span class="text-decoration-line-through text-muted">\$([0-9,]+) UND</span>', card))
        q = _money(_one(r'<span class="text-danger fw-bold">\$([0-9,]+) UND</span>', card))
        obj = json.loads(html.unescape(_one(r"""<input type="number" min="1" value="1" required\s+data-oproducto='([^']+)'""", card)), parse_float=Decimal)
        if obj.get("IdProducto") != int(sku) or obj.get("Presentacion") != "UND" or obj.get("Precio") != q or obj.get("CantUnidad") != 0:
            raise ValueError("MyTienda price or quantity evidence differs")
        if _one(r'<button type="button"\s+class="btn btn-danger mt-1 m-2  agregarcarrito"\s+data-IdProducto="([0-9]+)"', card) != sku:
            raise ValueError("MyTienda reviewed product unavailable")
        if n <= q or 100*(n-q) < 5*n:
            return None
        if abs(100*(n-q)/n - pct) >= 1:
            raise ValueError("MyTienda discount badge differs")
        return CrawledOffer(id=ident, catalog_id=self.catalog_id, retailer=self.retailer,
                            country=self.country, product_name=name, normal_price=str(n), promo_price=str(q),
                            currency="COP", image_url=image, source_url=LISTING, observed_at=observed,
                            locations=[LOCATION.copy()], package_size=size)

    def fetch(self, root, today):
        catalog = json.loads((root/"pretio/promos/catalog_app.json").read_bytes())
        rows = [r for r in catalog["items"] if r["id"] == self.catalog_id]
        if len(rows) != 1 or rows[0]["url"] != LISTING or rows[0]["locations"] != [LOCATION]:
            raise ValueError("MyTienda catalog scope changed")
        feed = json.loads((root/"pretio/promos/highlights/global/CO.json").read_bytes())
        for row in feed["items"]:
            if row["catalog_id"] == self.catalog_id and (row["id"] not in REVIEWED or
                    row["source_url"] != LISTING or row["locations"] != [LOCATION]):
                raise ValueError("MyTienda unreviewed prior item")
        # Anonymous isolated cookie jar, ordinary branch-selector operation.
        # Only public browse/search actions; no login, cart or purchase.
        opener = build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar()), _NoRedirect())
        _request(opener, LISTING)
        if _request(opener, BASE+"/Tienda/ChangeAddressSelectedSede", {"IdSede": 7}) != "OK":
            raise ValueError("MyTienda branch selection failed")
        _scope(_request(opener, LISTING))
        pages = []
        present_skus = set()
        for term in ("ZARZAL", "ARROZ FEDERAL ARTESANO"):
            payload = dict(Nombre=term, IdCategoria="", IdGrupoCategoria="", OrdenarPor="default",
                           OrdenDireccion="asc", PrecioMinimo="", PrecioMaximo="", SoloPromocion="true",
                           IdProveedor="", IdMarca="", PaginaActual=1)
            data = json.loads(_request(opener, BASE+"/Tienda/ListarProductoNombre", payload))
            page, skus = _complete_search(data)
            if present_skus & skus:
                raise ValueError("MyTienda duplicate search result")
            pages.append(page)
            present_skus.update(skus)
        _scope(_request(opener, LISTING))
        observed = utc_now_iso()
        # A missing SKU is no longer a promotion only if both searches
        # completed with matching server counts and verified branch scope.
        result = [self.parse("".join(pages), ident, observed) for ident in REVIEWED
                  if ident.rsplit("-", 1)[-1] in present_skus]
        result = [row for row in result if row is not None]
        if any(not _image_live(row.image_url) for row in result):
            raise ValueError("MyTienda image unavailable")
        return result
