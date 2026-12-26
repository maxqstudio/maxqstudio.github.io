"""Revalidate reviewed Farmacenter Paraguay online offers; branch stock varies."""
from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from urllib.request import Request, urlopen

from ..models import CrawledOffer, USER_AGENT, http_get_text, utc_now_iso

LISTING = "https://www.farmacenter.com.py/catalogo?grp=252"
LOCATIONS = [{'type': 'city',
  'country_code': 'PY',
  'country': 'Paraguay',
  'province_code': 'geonames:3439137',
  'province': 'Central Department',
  'city_code': 'geonames:3437863',
  'city': 'Lambaré'},
 {'type': 'city',
  'country_code': 'PY',
  'country': 'Paraguay',
  'province_code': 'geonames:3439137',
  'province': 'Central Department',
  'city_code': 'geonames:3437056',
  'city': 'San Lorenzo'},
 {'type': 'city',
  'country_code': 'PY',
  'country': 'Paraguay',
  'province_code': 'geonames:3439440',
  'province': 'Alto Paraná Department',
  'city_code': 'geonames:3439101',
  'city': 'Ciudad del Este'},
 {'type': 'city',
  'country_code': 'PY',
  'country': 'Paraguay',
  'province_code': 'geonames:3474570',
  'province': 'Asuncion',
  'city_code': 'geonames:3439389',
  'city': 'Asunción'}]
REVIEWED = {'obs24-farmacenter-py-10034187': ('10034187',
                                   'https://www.farmacenter.com.py/catalogo/palmolive-jab-liq-smot-mora-y-ban-250-ml_10034187_10034187',
                                   'PALMOLIVE JAB LIQ SMOT MORA Y BAN 250 ML',
                                   '//f.fcdn.app/imgs/a1f459/www.farmacenter.com.py/farmpy/e9d3/original/catalogo/10034187_10034187_1/1024-1024/palmolive-jab-liq-smot-mora-y-ban-250-ml-unica.jpg',
                                   'https://f.fcdn.app/imgs/38c631/www.farmacenter.com.py/farmpy/e9d3/webp/catalogo/10034187_10034187_1/1000x1000/palmolive-jab-liq-smot-mora-y-ban-250-ml-unica.jpg',
                                   'Palmolive Smoothies Blackberry & Banana Liquid Soap 250 ml (online; '
                                   'confirm branch stock)',
                                   '250 ml',
                                   [{'type': 'city',
                                     'country_code': 'PY',
                                     'country': 'Paraguay',
                                     'province_code': 'geonames:3439440',
                                     'province': 'Alto Paraná Department',
                                     'city_code': 'geonames:3439101',
                                     'city': 'Ciudad del Este'},
                                    {'type': 'city',
                                     'country_code': 'PY',
                                     'country': 'Paraguay',
                                     'province_code': 'geonames:3474570',
                                     'province': 'Asuncion',
                                     'city_code': 'geonames:3439389',
                                     'city': 'Asunción'}]),
 'obs24-farmacenter-py-10006563': ('10006563',
                                   'https://www.farmacenter.com.py/catalogo/protex-jabon-liq-x-250-ml-men-sport-uni_10006563_10006563',
                                   'PROTEX JABON LIQ.X 250 ML. MEN SPORT UNI',
                                   '//f.fcdn.app/imgs/6ca3d5/www.farmacenter.com.py/farmpy/d83a/original/catalogo/10006563_10006563_1/1024-1024/protex-jabon-liq-x-250-ml-men-sport-uni-unica.jpg',
                                   'https://f.fcdn.app/imgs/8b61b0/www.farmacenter.com.py/farmpy/d83a/webp/catalogo/10006563_10006563_1/1000x1000/protex-jabon-liq-x-250-ml-men-sport-uni-unica.jpg',
                                   'Protex Men Sport Liquid Soap 250 ml (online; confirm branch stock)',
                                   '250 ml',
                                   [{'type': 'city',
                                     'country_code': 'PY',
                                     'country': 'Paraguay',
                                     'province_code': 'geonames:3439137',
                                     'province': 'Central Department',
                                     'city_code': 'geonames:3437863',
                                     'city': 'Lambaré'},
                                    {'type': 'city',
                                     'country_code': 'PY',
                                     'country': 'Paraguay',
                                     'province_code': 'geonames:3439137',
                                     'province': 'Central Department',
                                     'city_code': 'geonames:3437056',
                                     'city': 'San Lorenzo'},
                                    {'type': 'city',
                                     'country_code': 'PY',
                                     'country': 'Paraguay',
                                     'province_code': 'geonames:3439440',
                                     'province': 'Alto Paraná Department',
                                     'city_code': 'geonames:3439101',
                                     'city': 'Ciudad del Este'},
                                    {'type': 'city',
                                     'country_code': 'PY',
                                     'country': 'Paraguay',
                                     'province_code': 'geonames:3474570',
                                     'province': 'Asuncion',
                                     'city_code': 'geonames:3439389',
                                     'city': 'Asunción'}]),
 'obs24-farmacenter-py-10034186': ('10034186',
                                   'https://www.farmacenter.com.py/catalogo/colgate-cr-dent-total-interdental-140-gr_10034186_10034186',
                                   'COLGATE CR DENT TOTAL INTERDENTAL 140 GR',
                                   '//f.fcdn.app/imgs/63eab3/www.farmacenter.com.py/farmpy/f833/original/catalogo/10034186_10034186_1/1024-1024/colgate-cr-dent-total-interdental-140-gr-unica.jpg',
                                   'https://f.fcdn.app/imgs/4e4f56/www.farmacenter.com.py/farmpy/f833/webp/catalogo/10034186_10034186_1/1000x1000/colgate-cr-dent-total-interdental-140-gr-unica.jpg',
                                   'Colgate Total Interdental Toothpaste 140 g (online; confirm branch '
                                   'stock)',
                                   '140 g',
                                   [{'type': 'city',
                                     'country_code': 'PY',
                                     'country': 'Paraguay',
                                     'province_code': 'geonames:3439137',
                                     'province': 'Central Department',
                                     'city_code': 'geonames:3437863',
                                     'city': 'Lambaré'},
                                    {'type': 'city',
                                     'country_code': 'PY',
                                     'country': 'Paraguay',
                                     'province_code': 'geonames:3439137',
                                     'province': 'Central Department',
                                     'city_code': 'geonames:3437056',
                                     'city': 'San Lorenzo'},
                                    {'type': 'city',
                                     'country_code': 'PY',
                                     'country': 'Paraguay',
                                     'province_code': 'geonames:3474570',
                                     'province': 'Asuncion',
                                     'city_code': 'geonames:3439389',
                                     'city': 'Asunción'}])}

def _image_live(url):
    # Use the same normal public request user-agent as the crawler's HTML reader.
    with urlopen(Request(url, headers={"User-Agent": USER_AGENT, "Accept": "image/*"}), timeout=10) as response:
        data = response.read(16)
        return (response.status == 200 and response.geturl() == url
                and response.headers.get_content_type() == "image/webp"
                and data[:4] == b"RIFF" and data[8:12] == b"WEBP")


class PyFarmacenterAdapter:
    name = "py_farmacenter"
    country = "PY"
    retailer = "Farmacenter"
    catalog_id = "farmacenter-py-especial-web"
    max_items = len(REVIEWED)

    def parse(self, page, ident, observed):
        sku, url, title, original, image, name, size, locations = REVIEWED[ident]
        blocks = re.findall(r'id="_jsonDataFicha_">\s*(.*?)\s*</div>', page, re.S)
        if len(blocks) != 1:
            raise ValueError("Farmacenter product data missing")
        d = json.loads(blocks[0])
        v = d["variante"]
        if (d.get("sku") != {"fen":f"1:{sku}:{sku}:U:1","com":sku}
                or d["producto"].get("codigo") != sku or d.get("nombreCompleto") != title
                or d.get("nomPresentacion") != "U" or v.get("codigo") != sku
                or v.get("codigoCompleto") != sku + sku or v.get("nombre") != "única"
                or v.get("nombreCompleto") != title or v.get("url") != url
                or v.get("ordenVariante") != "1"
                or d["moneda"].get("cod") != "PYG" or d["moneda"].get("sim") != "PYG"
                or v.get("img", {}).get("u") != original):
            raise ValueError("Farmacenter product, currency or reviewed image changed")
        if v.get("tieneStock") is False:
            return None
        if v.get("tieneStock") is not True:
            raise ValueError("Farmacenter stock unknown")
        forms = re.findall(r'<form id="frmComprarArticulo"[^>]*>(.*?)</form>', page, re.S)
        if (len(forms) != 1 or f'name="sku" value="1:{sku}:{sku}:U:1"' not in forms[0]
                or 'name="qty" type="text" value="1"' not in forms[0]
                or not re.search(r'<button id="btnComprar" type="submit" class="btn btn01"\s*>Agregar</button>', forms[0])):
            raise ValueError("Farmacenter purchase terms changed")
        prices = re.findall(r'<div class="preciosWrapper" data-fn="fnRedondearDescuentos">\s*<div class="precios">\s*<del class="precio lista">\s*<span class="sim">PYG</span>\s*<span class="monto">([0-9.]+)</span>\s*</del>\s*<strong class="precio venta">\s*<span class="sim">PYG</span>\s*<span class="monto">([0-9.]+)</span>\s*</strong>\s*</div>', page)
        if len(prices) != 1:
            raise ValueError("Farmacenter exact sale price pair missing")
        normal, promo = (int(x.replace(".", "")) for x in prices[0])
        if type(d.get("precioMonto")) is not int or d["precioMonto"] != normal or normal <= 0 or promo <= 0:
            raise ValueError("Farmacenter inconsistent prices")
        if promo >= normal or 100*(normal-promo) < 5*normal:
            return None
        return CrawledOffer(id=ident, catalog_id=self.catalog_id, retailer=self.retailer, country=self.country,
                            product_name=name, normal_price=str(normal), promo_price=str(promo), currency="PYG",
                            source_url=url, image_url=image, observed_at=observed,
                            locations=[x.copy() for x in locations], package_size=size)

    def fetch(self, root, today):
        catalog = json.loads((root / "pretio/promos/catalog_app.json").read_bytes())
        rows = [r for r in catalog["items"] if r["id"] == self.catalog_id]
        if len(rows) != 1 or rows[0]["url"] != LISTING or rows[0]["locations"] != LOCATIONS:
            raise ValueError("Farmacenter catalog location or URL changed")
        feed = json.loads((root / "pretio/promos/highlights/global/PY.json").read_bytes())
        for row in feed["items"]:
            if row["catalog_id"] == self.catalog_id:
                reviewed = REVIEWED.get(row["id"])
                if not reviewed or row["source_url"] != reviewed[1] or row["locations"] != reviewed[-1]:
                    raise ValueError("Farmacenter unreviewed prior item")
        observed = utc_now_iso()

        def fetch_one(ident):
            row = self.parse(http_get_text(REVIEWED[ident][1]), ident, observed)
            if row and not _image_live(row.image_url):
                raise ValueError("Farmacenter reviewed image unavailable")
            return row

        with ThreadPoolExecutor(max_workers=3) as pool:
            return [x for x in pool.map(fetch_one, REVIEWED) if x]
