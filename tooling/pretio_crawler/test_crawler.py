"""Offline unit tests for Pretio daily crawler adapters and dual v1/v2 builder."""
from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from datetime import date
from copy import deepcopy
from unittest.mock import patch
from pathlib import Path

from tooling.pretio_crawler.adapters.cl_super10 import ClSuper10Adapter, HEADING
from tooling.pretio_crawler.adapters.de_aldi_nord import DeAldiNordAdapter
from tooling.pretio_crawler.adapters.my_cyk_penang import MyCykPenangAdapter
from tooling.pretio_crawler.adapters.id_guardian import IdGuardianAdapter
from tooling.pretio_crawler.adapters.id_tiptop import IdTipTopAdapter, OUTLET_ID, rawamangun_location, _regular_catalog
from tooling.pretio_crawler.adapters.lidl_schwarz import make_ch_lidl_adapter
from tooling.pretio_crawler.builder import _cap_items, apply_crawler_results, validate_live_v2
from tooling.pretio_crawler.models import (
    AdapterResult,
    CrawledOffer,
    canonical_country_location,
    canonical_province_locations,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


class CrawlerAdapterTests(unittest.TestCase):
    def test_unconfigured_web_bot_auth_adapters_are_not_scheduled(self):
        from tooling.pretio_crawler.adapters import ALL_ADAPTERS, DISABLED_ADAPTERS

        active = {adapter.name for adapter in ALL_ADAPTERS}
        held = {"ph_global_pacific", "py_xmarket", "iq_cosmeticca"}
        self.assertTrue(held <= DISABLED_ADAPTERS.keys())
        self.assertFalse(held & active)
        self.assertTrue({"ph_iloilo", "py_electrojet", "iq_home1raq"} <= active)

    def test_aredo_exact_product_price_and_swiss_shipping(self):
        from .adapters.ch_aredo import ChAredoAdapter, SLUG, NAME, PDP, IMAGE
        a = ChAredoAdapter()
        prices = ('<div class="price__compare-at visible" data-price-compare-container>'
                  '<span class="visually-hidden">Ursprünglicher Preis</span>'
                  '<span class="money price__compare-at--single" data-price-compare>CHF 1,397.00</span></div>'
                  '<div class="price__current price__current--on-sale" data-price-container>'
                  '<span class="visually-hidden">Aktueller Preis</span><span class="money" data-price>CHF 918.00</span></div>')
        listing = (f'<div class="productgrid--item sale" data-product-item data-product-quickshop-url="/collections/sale/products/{SLUG}">'
                   +prices+f'<h3 class="productitem--title"><a href="/collections/sale/products/{SLUG}" data-product-page-link>{NAME}</a></h3></div>')
        p = {"@type":"Product","name":NAME,"sku":"47675","image":IMAGE,"brand":{"name":"Aredo"},
             "offers":{"url":PDP+"?variant=53908185809225","priceCurrency":"CHF","price":918,
                       "availability":"http://schema.org/InStock","itemCondition":"http://schema.org/NewCondition",
                       "seller":{"name":"Aredo"},"shippingDetails":{"shippingDestination":{"addressCountry":"CH"}}}}
        detail = ('<script type="application/ld+json">'+json.dumps(p)+'</script>'
                  +'<div class="price product__price ">'+prices+'</div>'
                  +'<button type="submit" data-product-atc><span class="atc-button--text">Zum Warenkorb hinzufügen</span></button>'
                  +'zzgl. <a href="/pages/versandinformationen">Versandkosten</a>')
        loc = canonical_country_location(REPO_ROOT,"CH")
        parse = lambda l,d:a.parse(l,d,loc,"2027-01-02T13:00:00Z")
        result = parse(listing,detail)
        self.assertEqual((result.normal_price,result.promo_price),("1397.00","918.00"))
        self.assertTrue(result.is_countrywide)
        self.assertIsNone(result.valid_until)
        self.assertIsNone(parse("",detail))
        self.assertIsNone(parse(listing,detail.replace("InStock","OutOfStock")))
        for bad in (detail.replace("CHF 918.00","CHF 919.00"),detail.replace(IMAGE,"https://example.com/x.jpg"),
                    detail.replace('"CHF"','"EUR"'),detail.replace('"CH"','"DE"'),
                    detail.replace('"47675"','"47676"'),detail.replace("data-product-atc","disabled data-product-atc")):
            with self.assertRaises(ValueError):
                parse(listing,bad)
        with self.assertRaises(ValueError):
            parse(listing+listing,detail)

    def test_mandaue_foam_exact_variant_price_and_regional_stock(self):
        from .adapters.ph_mandaue_foam import PhMandaueFoamAdapter, BASE, SLUG, NAME, PDP, IMAGE, VARIANT
        a = PhMandaueFoamAdapter()
        prices = ('<sale-price class="text-on-sale"><span class="sr-only">Sale price</span>₱8,890.00</sale-price>'
                  '<compare-at-price><span class="sr-only">Regular price</span>₱12,700.00</compare-at-price>')
        listing = (f'<product-card handle="{SLUG}"><a href="/products/{SLUG}" class="bold" data-instant>{NAME}</a>'
                   + prices + '</product-card>')
        p = {"@type": "Product", "name": NAME, "url": BASE+"/products/"+SLUG,
             "image": {"url":IMAGE,"name":"#color_Beige"},
             "offers":[{"name":"Beige","sku":"79623","url":PDP,"priceCurrency":"PHP",
                        "price":8890,"availability":"https://schema.org/InStock",
                        "priceValidUntil":"2027-01-12"}]}
        detail = ('<script type="application/ld+json">'+json.dumps(p)+'</script>'
                  + '<price-list>'+prices.replace('<sale-price ', '<sale-price form="product-form-2040258625651-template--12__main" ')+ '</price-list>'
                  + f'<div class="warehouse-list__variant" data-variant-id="{VARIANT}">'
                  + '<p class="warehouse-list__item">Metro Manila Area:<span class="warehouse-list__status warehouse-list__status--in-stock">In stock</span></p></div>'
                  + f'<input name="id" value="{VARIANT}"><button type="submit">Add to cart</button>')
        loc = canonical_province_locations(REPO_ROOT, "PH", ["geonames:7521311"])
        parse = lambda l,d: a.parse(l,d,loc,"2027-01-02T12:00:00Z")
        result = parse(listing,detail)
        self.assertEqual((result.normal_price,result.promo_price),("12700.00","8890.00"))
        self.assertEqual(result.locations,loc)
        self.assertIsNone(result.valid_until)
        self.assertIsNone(parse("", detail))
        self.assertIsNone(parse(listing, detail.replace("InStock","OutOfStock")))
        self.assertIsNone(parse(listing, detail.replace("status--in-stock","status--out-of-stock").replace(">In stock<",">Out of stock<")))
        for bad in (detail.replace("₱8,890.00","₱8,990.00"),
                    detail.replace(IMAGE,"https://example.com/p.png"),
                    detail.replace('"PHP"','"USD"'),
                    detail.replace('"79623"','"79622"'),
                    detail.replace("Metro Manila Area","Cebu Area"),
                    detail.replace('data-variant-id=', 'hidden data-variant-id=')):
            with self.assertRaises(ValueError):
                parse(listing,bad)
        with self.assertRaises(ValueError):
            parse(listing+listing,detail)

    def test_mazmoon_exact_listing_pdp_scope_and_stock(self):
        from .adapters.iq_mazmoon import IqMazmoonAdapter, REVIEWED, BASE, CDN
        a=IqMazmoonAdapter(); row=REVIEWED[0]
        slug,name,sku,brand=row
        u=BASE+"/en/p/"+slug;im=CDN+slug+"/1.jpg"
        listing=(f'<article data-mz-product="id"><a href="/en/p/{slug}">{name}</a>'
                 '<span class="text-[15px] truncate font-extrabold leading-tight text-primary">15,000 IQD</span>'
                 '<span class="text-xs truncate leading-snug text-muted line-through decoration-muted/70">25,000 IQD</span></article>')
        p={"@type":"Product","name":name,"sku":sku,"url":u,"brand":{"name":brand},"image":[im],
           "offers":{"url":u,"priceCurrency":"IQD","price":15000,"priceSpecification":{"priceCurrency":"IQD",
             "priceType":"https://schema.org/StrikethroughPrice","price":25000},
             "itemCondition":"https://schema.org/NewCondition","availability":"https://schema.org/InStock",
             "seller":{"@id":BASE+"/#store"},"shippingDetails":{"shippingDestination":{"addressCountry":"IQ"}}}}
        detail=(f'<p>Model : {sku} ● In stock 15,000 IQD 25,000 IQD</p><button>Add to cart</button><button>Buy now</button>'
                '<script type="application/ld+json">'+json.dumps(p)+'</script>')
        parse=lambda l,d:a.parse(l,d,row,[{"type":"country","country_code":"IQ"}],"2027-01-02T11:00:19Z")
        r=parse(listing,detail)
        self.assertEqual((r.normal_price,r.promo_price),("25000","15000"))
        self.assertIsNone(r.valid_until)
        self.assertIsNone(parse("",detail))
        self.assertIsNone(parse(listing,detail.replace("InStock","OutOfStock")))
        for bad in (detail.replace("15,000 IQD","19,000 IQD"),detail.replace(im,"https://example.com/f.jpg"),
                    detail.replace('"IQD"','"USD"'),detail.replace('"IQ"','"US"'),
                    detail.replace("StrikethroughPrice","ListPrice")):
            with self.assertRaises(ValueError):
                parse(listing,bad)
        with self.assertRaises(ValueError):
            parse(listing+listing,detail)

    def test_innogar_cash_price_and_identity(self):
        from html import escape
        from .adapters.py_innogar import PyInnogarAdapter, PDP, IMAGE, NAME, SLUG
        a = PyInnogarAdapter()
        meta = escape(json.dumps({"id":1789,"slug":SLUG,"nombre":NAME,"cod":"AR-4373",
                  "foto":"f/e51c616274334e1a:webp:1080,720,360","antes":5790000,"precio":4998000}),quote=True)
        old = '<p class="antes"><span class="sr">Antes </span>Gs. 5.790.000</p>'
        listing = (f'<article class="tarj con-oferta" data-prod data-id="1789" data-p="{meta}">'
                   f'<span class="stk ok"></span><a href="/p/{SLUG}/"><img src="{IMAGE}"></a>{old}'
                   '<p class="precio rebaja"><span class="sr">Ahora </span>Gs. 4.998.000</p></article>')
        p = {"@type":"Product","name":NAME,"sku":"AR-4373","brand":{"name":"Innogar"},"image":[IMAGE],
             "offers":{"price":4998000,"priceCurrency":"PYG","url":PDP,"itemCondition":"https://schema.org/NewCondition",
                       "availability":"https://schema.org/InStock","seller":{"name":"Innogar"}}}
        detail = (f'<article class="ficha wrap" id="ficha" data-prod data-ficha data-id="1789" data-p="{meta}">'
                  f'<div class="v v-contado">{old}<p class="grande rebaja">Gs. 4.998.000</p></div>'
                  '<button class="btn g agregar" type="button" data-accion="agregar">Add</button></article>'
                  '<script type="application/ld+json">'+json.dumps(p)+'</script>')
        parse = lambda l,d: a.parse(l,d,[{"type":"country","country_code":"PY"}],"2027-01-02T10:29:55Z")
        result = parse(listing,detail)
        self.assertEqual((result.normal_price,result.promo_price),("5790000","4998000"))
        self.assertIsNone(result.valid_until)
        self.assertIsNone(parse("",detail))
        self.assertIsNone(parse(listing,detail.replace("InStock","OutOfStock")))
        for bad in (detail.replace("4.998.000","600.000"),detail.replace(IMAGE,"https://example.com/x.webp"),
                    detail.replace('"PYG"','"USD"'),detail.replace('"AR-4373"','"AR-4374"')):
            with self.assertRaises(ValueError):
                parse(listing,bad)
        with self.assertRaises(ValueError):
            parse(listing+listing,detail)

    def test_whole_natural_exact_own_price_stock_scope(self):
        from .adapters.us_whole_natural import UsWholeNaturalAdapter, PDP, IMAGE, NAME
        a = UsWholeNaturalAdapter()
        prices = ('<div class="price-section price-section--withoutTax non-sale-price--withoutTax" >'
                  '<span data-product-non-sale-price-without-tax>$5.95</span></div>'
                  '<div class="price-section price-section--withoutTax price--withoutTax" >'
                  '<span data-product-price-without-tax>$4.95</span></div>')
        listing = f'<article data-test="card-4859" data-name="{NAME}"><a href="{PDP}" data-button-type="add-cart">Add</a>{prices}</article>'
        p = {"@type":"Product","name":NAME,"url":PDP,"gtin14":"00852686051612","brand":{"name":"Shibolim"},
             "image":[IMAGE],"offers":{"url":PDP,"priceCurrency":"USD","itemCondition":"https://schema.org/NewCondition",
             "availability":"https://schema.org/InStock","price":"4.95","priceValidUntil":"2028-01-02",
             "shippingDetails":{"shippingDestination":{"addressCountry":"US"}}}}
        detail = (f'<section class="productView-details product-data"><h1 class="productView-title">{NAME}</h1>{prices}</section>'
                  '<input id="form-action-addToCart" value="Add to Cart">'
                  '<script type="application/ld+json">'+json.dumps(p)+'</script>')
        parse = lambda l,d: a.parse(l,d,[{"type":"country","country_code":"US"}],"2027-01-02T09:58:00Z")
        result = parse(listing,detail)
        self.assertEqual((result.normal_price,result.promo_price,result.pack_count),("5.95","4.95",4))
        self.assertIsNone(result.valid_until)
        self.assertIsNone(parse("",detail))
        self.assertIsNone(parse(listing,detail.replace("InStock","OutOfStock")))
        self.assertIsNone(parse(listing,detail.replace('value="Add to Cart"','disabled value="Add to Cart"')))
        for bad in (detail.replace("$5.95","$5.85"),detail.replace(IMAGE,"https://example.com/x.jpg"),
                    detail.replace('"USD"','"EUR"'),detail.replace('"US"','"CA"')):
            with self.assertRaises(ValueError):
                parse(listing,bad)
        with self.assertRaises(ValueError):
            parse(listing+listing,detail)
        with self.assertRaises(ValueError):
            parse(listing.replace('non-sale-price--withoutTax" >', 'non-sale-price--withoutTax" style="display: none;">'),detail)

    def test_tienda_porcelana_reviewed_price_image_and_stock(self):
        from .adapters.es_tienda_porcelana import EsTiendaPorcelanaAdapter, PDP, IMAGE, NAME
        a = EsTiendaPorcelanaAdapter()
        prices = ('<span class="price-label">Precio especial</span><span id="product-price-1127" data-price-amount="430.46" data-price-type="finalPrice"><span class="price">430,46 €</span></span>'
                  '<span class="price-label">Precio habitual</span><span id="old-price-1127" data-price-amount="608" data-price-type="oldPrice"><span class="price">608,00 €</span></span>')
        listing = f'<li class="item product product-item"><a href="{PDP}">{NAME}</a>{prices}</li>'
        p = {"@type": "Product", "name": NAME, "sku": NAME, "image": IMAGE, "brand": {"name": "Vista Alegre"},
             "offers": {"url": PDP, "priceCurrency": "EUR", "price": "430.46", "availability": "https://schema.org/InStock"}}
        detail = ('<div class="price-box price-final_price" data-role="priceBox" data-product-id="1127">'+prices+'</div>'
                  '<button id="product-addtocart-button"></button><script type="application/ld+json">'+json.dumps(p)+'</script>')
        parse = lambda l,d: a.parse(l,d,[{"type":"province"}],"2027-01-02T08:30:00Z")
        self.assertEqual((parse(listing,detail).normal_price,parse(listing,detail).promo_price),("608.00","430.46"))
        for bad in (detail.replace("430,46","430,45"),detail.replace(IMAGE,"https://example.com/x.jpg"),detail.replace('"EUR"','"USD"')):
            with self.assertRaises(ValueError):
                parse(listing,bad)
        self.assertIsNone(parse(listing,detail.replace("InStock","OutOfStock")))
        self.assertIsNone(parse(listing,detail.replace('id="product-addtocart-button"','disabled id="product-addtocart-button"')))
        with self.assertRaises(ValueError):
            parse(listing+listing,detail)

    def test_continente_rotating_listing_linked_brand_fallback(self):
        from .adapters.pt_continente import BASE, BRAND_LISTING, discover_candidates
        sku = "8585600"
        url = BASE + "/produto/tabua-puzzle-com-4-pecas-bambu-bazarao-" + sku + ".html"
        image = BASE + "/dw/image/v2/BDVS_PRD/on/demandware.static/-/Sites-col-master-catalog/default/dwf5df0c53/images/col/858/" + sku + "-frente.jpg?sw=280&sh=280"
        card = f'<a href="{url}"><img src="{image}"></a>'
        with patch("tooling.pretio_crawler.adapters.pt_continente._get", return_value=card) as get, patch("tooling.pretio_crawler.adapters.pt_continente.sleep"):
            self.assertEqual(discover_candidates(f'<a href="{BRAND_LISTING}">Bazarão</a>'), [(url, sku, image)])
            get.assert_called_once_with(BRAND_LISTING, 5_000_000)
            get.reset_mock()
            self.assertEqual(discover_candidates(card), [(url, sku, image)])
            get.assert_not_called()
            with self.assertRaises(ValueError):
                discover_candidates('<a href="https://example.org/">Bazarão</a>')
            get.assert_not_called()

    def test_lmtd_egypt_exact_grey_variant(self):
        from tooling.pretio_crawler.adapters.eg_lmtd import EgLmtdAdapter, URL, IMAGE, BASE, VARIANT_ID
        a = EgLmtdAdapter()
        listing = (f'<li data-hook="product-list-grid-item"><div data-slug="bubble-pots"><a href="{URL}">'
                   '<p data-hook="product-item-name">Bubble Pots</p>'
                   '<span data-hook="product-item-price-before-discount" data-wix-original-price="EGP 650.00">EGP 650.00</span>'
                   '<span data-hook="product-item-price-to-pay" data-wix-price="EGP 520.00">EGP 520.00</span></a></div></li>')
        product = {"@type": "Product", "name": "Bubble Pots", "description": "18cm by 16cm",
                   "image": [{"contentUrl": IMAGE}], "offers": {"url": URL, "priceCurrency": "EGP", "price": "520",
                    "availability": "https://schema.org/InStock", "seller": {"@type": "Organization",
                    "name": "LMTD EG", "sameAs": BASE}}}
        row = {"id": VARIANT_ID, "optionsSelections": [4], "isVisible": True, "availableForPreOrder": False,
               "isTrackingInventory": True, "hasDiscount": True, "price": 650, "comparePrice": 520,
               "inventory": {"status": "in_stock", "quantity": 1}}
        options = [{"title": "Color", "selections": [{"id": 4, "key": "Grey", "description": "Grey"}]}]
        detail = ('<script type="application/ld+json">' + json.dumps(product) + '</script>'
                  '<span data-hook="formatted-secondary-price" data-wix-original-price="EGP 650.00">EGP 650.00</span>'
                  '<span data-hook="formatted-primary-price" data-wix-price="EGP 520.00">EGP 520.00</span>'
                  '<script>' + json.dumps({"options": options, "productItems": [row]}, separators=(",", ":")) + '</script>')
        parse = lambda l, d: a.parse(l, d, "2027-01-02T07:01:00Z")
        item = parse(listing, detail)
        self.assertEqual((item.normal_price, item.promo_price, item.variant), ("650.00", "520.00", "Grey"))
        self.assertIsNone(item.valid_until)
        self.assertTrue(item.is_countrywide)
        for bad in (detail.replace('"quantity":1', '"quantity":0'), detail.replace('"Grey"', '"Blue"'),
                    detail.replace('"price":650', '"price":660'), detail.replace(IMAGE, 'https://other.example/photo.jpg'),
                    detail.replace('"priceCurrency": "EGP"', '"priceCurrency": "USD"')):
            with self.assertRaises(ValueError):
                parse(listing, bad)
        with self.assertRaises(ValueError):
            parse(listing + listing, detail)

    def test_lidl_de_exact_national_online_offer(self):
        from html import escape
        from tooling.pretio_crawler.adapters.de_lidl import DeLidlAdapter, REVIEWED, BASE
        loc = canonical_country_location(REPO_ROOT, "DE")
        a = DeLidlAdapter()
        for sku, (slug, title, name, image_file) in REVIEWED.items():
            image = BASE + "/assets/" + image_file
            price = {"oldPrice": 24.99, "price": 17.99, "currencyCode": "EUR",
                     "variantsHaveDifferentPrices": False, "startDate": "2026-12-24T23:00Z",
                     "endDate": "2027-01-10T22:59:59Z", "endDateExclusive": "2027-01-10T23:00Z",
                     "discount": {"deletedPrice": 24.99, "fromRecommendedPrice": False,
                                  "fromNormalPriceForLidlPlus": False, "showFrom": False,
                                  "showUpTo": False, "showDiscount": True}}
            item = {"productId": sku, "fullTitle": title, "canonicalUrl": f"/p/{slug}/p{sku}",
                    "image": image, "imageList_V1": [{"image": image}], "isUsedProduct": False,
                    "multipack": False, "timezoneId": "Europe/Berlin", "preventSelling": False,
                    "online": True, "price": price,
                    "stockAvailability": {"onlineAvailable": True, "minOrderableQuantity": 1},
                    "zones": {"DE1": {"id": "DE1", "zone": "DE National", "currentPrice": deepcopy(price),
                                     "statusOnlineActual": "ONLINE",
                                     "deliveryCharges": {"freeDelivery": False, "homeDeliveryCharge": 5.95}}}}
            render = lambda rows: '<div data-grid-data="' + escape(json.dumps(rows), quote=True) + '"></div>'
            parse = lambda rows, now="2026-12-28T21:30:00Z": a.parse_html(render(rows), sku, locations=loc, observed_at=now)
            result = parse([item])
            self.assertEqual((result.id, result.normal_price, result.promo_price), (f"lidl-de-{sku}", "24.99", "17.99"))
            self.assertEqual((result.valid_from, result.valid_until), ("2026-12-25", "2027-01-10"))
            self.assertEqual(result.product_name, name + " (online; zzgl. Versand)")
            self.assertTrue(result.is_countrywide)
            self.assertIsNone(parse([item], "2027-01-10T23:00:00Z"))
            self.assertIsNone(parse([item], "2026-12-24T22:59:59Z"))
            for key, val in (("fromRecommendedPrice", True), ("fromNormalPriceForLidlPlus", True), ("showFrom", True)):
                bad = deepcopy(item)
                bad["price"]["discount"][key] = val
                bad["zones"]["DE1"]["currentPrice"] = deepcopy(bad["price"])
                self.assertIsNone(parse([bad]))
            bad = deepcopy(item)
            bad["stockAvailability"]["onlineAvailable"] = False
            self.assertIsNone(parse([bad]))
            for key, val in (("image", "https://evil.test/wrong.png"), ("canonicalUrl", "/p/wrong"), ("fullTitle", "wrong"),
                             ("timezoneId", "UTC"), ("preventSelling", True)):
                bad = {**item, key: val}
                with self.assertRaises(ValueError):
                    parse([bad])
            bad = deepcopy(item)
            bad["zones"]["DE1"]["currentPrice"]["price"] = 18.99
            with self.assertRaises(ValueError):
                parse([bad])
            bad = deepcopy(item)
            del bad["stockAvailability"]["onlineAvailable"]
            with self.assertRaises(ValueError):
                parse([bad])
            with self.assertRaises(ValueError):
                parse([item, item])

    def test_gusto_reviewed_promo_identity_pln_stock_and_reference(self):
        from tooling.pretio_crawler.adapters.pl_gusto import PlGustoAdapter, REVIEWED
        a = PlGustoAdapter()
        for pid, (path, title, sku, image_id, filename, label) in REVIEWED.items():
            image = f"/environment/cache/images/productGfx_{image_id}_300_300/{filename}"
            listing = (f'<div data-product-id="{pid}" data-producer="Gusto" class="product product_view-extended s-grid-3 product-main-wrap unit-price-info product_with-lowest-price">'
                       f'<a href="{path}"><span class="productname">{title}</span></a><img data-src-alt="{image}">'
                       '<p><em>3,25 zł</em></p><p class="price__regular">Cena regularna: <del class="price__inactive">4,33 zł</del></p>'
                       '<strong class="js__omnibus-price-gross price__inactive">4,33 zł</strong>'
                       '<form class="basket" action="/pl/basket/add/post" method="post"><span class="unit">szt.</span>'
                       '<button class="addtobasket btn btn-red" type="submit"></button></form></div>')
            detail = (f'<meta property="og:title" content="{title}"><meta itemprop="sku" content="{sku}">'
                      f'<link itemprop="image" href="/userdata/public/gfx/{image_id}/{filename}">'
                      '<em class="main-price color">3,25 zł</em><del>4,33 zł</del>'
                      '<span class="none" itemprop="price">3.25</span><strong class="js__omnibus-price">4,33 zł</strong>'
                      '<meta itemprop="priceCurrency" content="PLN"><link itemprop="availability" href="https://schema.org/InStock">'
                      f'<input value="{pid}" name="product_id"><button type="submit" class="addtobasket btn btn-red"></button>')
            parse = lambda l, d: a.parse(l, d, pid, "2026-12-27T16:30:00Z")
            result = parse(listing, detail)
            self.assertEqual((result.id, result.normal_price, result.promo_price), ("obs24-gusto-pl-"+sku.lower(), "4.33", "3.25"))
            self.assertTrue(result.is_countrywide)
            self.assertEqual(result.package_size, "100 g")
            self.assertIsNone(result.valid_until)
            for bad in (detail.replace(sku, "UNKNOWN"), detail.replace(filename, "wrong.jpg"), detail.replace("InStock", "OutOfStock"),
                        detail.replace("PLN", "EUR"), detail.replace("3.25", "3.26")):
                with self.assertRaises(ValueError):
                    parse(listing, bad)
            for bad in (listing + listing, listing.replace(path, "/wrong"), listing.replace("szt.", "kg"),
                        listing.replace("3,25", "3,26"), listing.replace('data-src-alt', 'data-src')):
                with self.assertRaises(ValueError):
                    parse(bad, detail)
            # Product gone from a valid promotion listing (other promo card present): ended, not an error.
            other = listing.replace(f'data-product-id="{pid}"', 'data-product-id="999"')
            self.assertIsNone(parse(other, detail))
            # Listing without any recognisable promotion card: markup changed, stay an error.
            for bad in ('<div class="empty"></div>', listing.replace("product_with-lowest-price", "product_plain")):
                with self.assertRaises(ValueError):
                    parse(bad, detail)
            for low in ("3,25", "3,30", "4,50"):
                self.assertIsNone(parse(listing.replace('price__inactive">4,33 zł</strong>', f'price__inactive">{low} zł</strong>'),
                                         detail.replace('js__omnibus-price">4,33 zł</strong>', f'js__omnibus-price">{low} zł</strong>')))
            lower = parse(listing.replace('price__inactive">4,33 zł</strong>', 'price__inactive">3,95 zł</strong>'),
                          detail.replace('js__omnibus-price">4,33 zł</strong>', 'js__omnibus-price">3,95 zł</strong>'))
            self.assertEqual(lower.normal_price, "3.95")

    def test_dht_exact_promo_card_detail_stock_and_omnibus(self):
        from tooling.pretio_crawler.adapters.pl_dht import PlDhtAdapter, REVIEWED, BASE
        from html import escape
        a = PlDhtAdapter()
        for sku, (path, title, image, _) in REVIEWED.items():
            listing = (f'<div data-product-id="{sku}" class="product product_view-extended s-grid-3 product-main-wrap product_with-lowest-price">'
                       f'<a href="{path}"><span class="productname">{escape(title)}</span></a>'
                       f'<img data-src="{image.replace("_500_500/", "_300_300/")}?overlay=1">'
                       '<p><em>2,35 zł</em></p><p class="price__regular">Cena regularna: <del class="price__inactive">3,49 zł</del></p>'
                       '<strong class="price__inactive">3,49 zł</strong><form class="basket" action="/pl/basket/add/post" method="post">'
                       '<span class="unit">szt.</span><button class="addtobasket btn btn-red" type="submit"></button></form></div>')
            detail = (f'<meta property="og:title" content="{escape(title)}"><meta property="og:image" content="{BASE+image}">'
                      f'<em class="main-price color">2,35 zł</em>'
                      '<p class="price__regular">Cena regularna: <del class="price__inactive">3,49 zł</del></p>'
                      '<span class="none" itemprop="price">2.35</span><strong class="js__omnibus-price-gross price__inactive">3,49 zł</strong>'
                      '<meta itemprop="priceCurrency" content="PLN"><link itemprop="availability" href="https://schema.org/InStock">')
            parse = lambda l, d: a.parse(l, d, sku, "2026-12-27T09:30:00Z")
            item = parse(listing, detail)
            self.assertEqual((item.id, item.normal_price, item.promo_price), ("obs24-dht-pl-"+sku, "3.49", "2.35"))
            self.assertFalse(item.is_countrywide)
            self.assertIn("Warsaw pickup", item.product_name)
            self.assertEqual(item.locations[0]["city_code"], "geonames:756135")
            for changed in (detail.replace(escape(title), "wrong"), detail.replace(BASE+image, "https://other.example/x.png"),
                            detail.replace("InStock", "OutOfStock"), detail.replace("PLN", "EUR"), detail.replace("2.35", "2.36")):
                with self.assertRaises(ValueError):
                    parse(listing, changed)
            for changed in (listing.replace(path, "/other"), listing.replace("szt.", "kg"), listing+listing,
                            listing.replace("data-product-id", "data-other-id"), listing.replace("2,35", "2,36")):
                with self.assertRaises(ValueError):
                    parse(changed, detail)
            self.assertIsNone(parse(listing.replace('price__inactive">3,49 zł</strong>', 'price__inactive">2,29 zł</strong>'),
                                    detail.replace('price__inactive">3,49 zł</strong>', 'price__inactive">2,29 zł</strong>')))
            for low in ("2,35", "2,40", "3,59"):
                self.assertIsNone(parse(listing.replace('price__inactive">3,49 zł</strong>', f'price__inactive">{low} zł</strong>'),
                                        detail.replace('price__inactive">3,49 zł</strong>', f'price__inactive">{low} zł</strong>')))
            discounted = parse(listing.replace('price__inactive">3,49 zł</strong>', 'price__inactive">2,99 zł</strong>'),
                               detail.replace('price__inactive">3,49 zł</strong>', 'price__inactive">2,99 zł</strong>'))
            self.assertEqual(discounted.normal_price, "2.99")

    def test_luxuryliving_exact_catalog_sku_price_and_stock(self):
        import json
        from tooling.pretio_crawler.adapters.na_luxuryliving import NaLuxuryLivingAdapter, REVIEWED, BASE
        a=NaLuxuryLivingAdapter()
        prices='<del>1091</del><span>Original price was: N&#036;&nbsp;1,091.00.</span><ins>928</ins><span>Current price is: N&#036;&nbsp;928.00.</span>'
        for row in REVIEWED:
            sku,pid,slug,title,label,img,count=row
            url=BASE+"/product/"+slug+"/"
            image=BASE+"/wp-content/uploads/"+img
            listing=(f'<li class="product type-product post-{pid} instock sale purchasable product-type-simple">'
                     f'<a href="{url}" data-product_id="{pid}" data-product_sku="{sku}">Add to cart</a>{prices}</li>')
            product={"@type":"Product","name":title,"sku":sku,"url":url,"@id":url+"#product","image":image,
                     "description":"Set of 2 baskets." if count==2 else title,
                     "offers":[{"@type":"Offer","url":url,"seller":{"@type":"Organization","name":a.retailer,"url":BASE},
                     "availability":"http://schema.org/InStock","priceValidUntil":"2028-12-31",
                     "priceSpecification":[{"@type":"UnitPriceSpecification","price":"928.00","priceCurrency":"NAD","valueAddedTaxIncluded":True},
                     {"@type":"UnitPriceSpecification","price":"1091.00","priceCurrency":"NAD","valueAddedTaxIncluded":True,"priceType":"https://schema.org/ListPrice"}]}]}
            detail=(f'<script type="application/ld+json">{json.dumps(product)}</script><p class="price">{prices}</p>'
                    f'<p class="stock in-stock">2 in stock</p><button name="add-to-cart" value="{pid}" class="single_add_to_cart_button button alt">Add</button>')
            parse=lambda l,d:a.parse(l,d,row,"2027-01-02T05:31:00Z")
            item=parse(listing,detail)
            self.assertEqual((item.normal_price,item.promo_price),("1091.00","928.00"))
            self.assertIsNone(item.valid_until)
            self.assertEqual(item.pack_count,count)
            self.assertTrue(item.is_countrywide)
            for bad in (detail.replace("InStock","OutOfStock"),detail.replace("2 in stock","0 in stock"),detail.replace("NAD","USD"),
                        detail.replace(image,"https://other.example/img.jpg"),detail.replace("928.00","929.00",1)):
                with self.assertRaises(ValueError):
                    parse(listing,bad)
            for bad in (listing.replace("instock","outofstock"),listing.replace(f'data-product_sku="{sku}"','data-product_sku="wrong"'),listing+listing,
                        listing.replace("928.00","929.00")):
                with self.assertRaises(ValueError):
                    parse(bad,detail)

    def test_nonpesa_exact_city_products_prices_end_and_stock(self):
        from datetime import date
        from tooling.pretio_crawler.adapters.it_nonpesa import ItNonpesaAdapter, REVIEWED, BASE
        a = ItNonpesaAdapter()
        location = "<span>Pozzuoli, 80078</span><span>a domicilio</span><a onclick=\"showTimeSlotsModal('0010','home_dely')\"></a>"
        for sku,(ean,title,brand,size,slug) in REVIEWED.items():
            url=BASE+"/prodotto/"+slug
            image=BASE+"/public/uploads/prodotti/img/"+ean+"_0.jpg"
            listing=(location+f'<div class="pp-{sku} pprod aiz-card-box" data-pid="{sku}">'
                     '<div class="discount-info">-33% fino al 06/01</div>'
                     f'<a href="{url}"><img data-src="{image}" alt="{title}"></a>'
                     '<del class="fw-600 opacity-50 mr-1">€1,46</del><span class="fw-700 text-primary">€0,99</span>'
                     f'<input name="id" value="{sku}"></div>')
            detail=(location+f'<meta property="og:title" content="{title} | NonPesa.it - Spesa Online">'
                    f'<meta property="og:url" content="{url}"><meta property="og:image" content="{image}">'
                    '<span itemprop="priceCurrency" content="EUR"></span>'
                    '<del class="fs-20 opacity-60 mr-1"> €1,46 </del>'
                    '<span itemprop="price" content="€0,99">€0,99</span>'
                    '<span class="text-primary">fino al 06/01</span><link itemprop="availability" href="https://schema.org/InStock">'
                    f'<input name="id" value="{sku}">')
            parse=lambda l,d,t=date(2027,1,2):a.parse(l,d,sku,t,"2027-01-02T04:31:00Z")
            item=parse(listing,detail)
            self.assertEqual((item.normal_price,item.promo_price,item.valid_until),("1.46","0.99","2027-01-06"))
            self.assertEqual(item.locations[0]["city_code"],"geonames:3169984")
            self.assertEqual(item.barcode,ean)
            self.assertFalse(item.is_countrywide)
            self.assertIsNone(parse(listing,detail,date(2027,1,7)))
            for bad in (detail.replace("InStock","OutOfStock"),detail.replace("0010","0011"),detail.replace("€0,99","€0,98"),
                        detail.replace("06/01","07/01"),detail.replace(image,"https://other.example/img.jpg"),detail.replace("EUR","USD")):
                with self.assertRaises(ValueError):
                    parse(listing,bad)
            for bad in (listing.replace("Pozzuoli","Roma"),listing.replace(f'data-pid="{sku}"','data-pid="000"'),listing+listing):
                with self.assertRaises(ValueError):
                    parse(bad,detail)
            self.assertIsNone(parse(listing.replace("€1,46","€1,00"),detail.replace("€1,46","€1,00")))

    def test_groszekdt_exact_city_mango_date_stock_and_discount(self):
        from tooling.pretio_crawler.adapters.pl_groszekdt import PlGroszekdtAdapter, LISTING, PATH, IMAGE, BASE
        a = PlGroszekdtAdapter()
        listing = (f'<link rel="canonical" href="{LISTING}" /><body class="shop_product_promo shop_product_list">'
                   '<div data-product-id="9599" class="product product_view-extended s-grid-3 product-main-wrap product_with-lowest-price">'
                   f'<a href="{PATH}"><span class="productname">MANGO SZT</span></a>'
                   f'<img data-src="{IMAGE.replace("_500_500/", "_300_300/")}?overlay=1">'
                   '<p><em>4,99 zł</em></p><p class="price__regular">Cena regularna: <del class="price__inactive">7,99 zł</del></p>'
                   '<strong class="js__omnibus-price-gross price__inactive">7,99 zł</strong>'
                   '<form class="basket" action="/pl/basket/add/post" method="post"><span class="unit">szt.</span>'
                   '<button class="addtobasket btn btn-red" type="submit"></button></form></div>')
        detail = (f'<meta property="og:title" content="MANGO SZT"><meta property="og:image" content="{BASE+IMAGE}">'
                  '<em class="main-price color">4,99 zł</em>'
                  '<p class="price__regular">Cena regularna: <del class="price__inactive">7,99 zł</del></p>'
                  '<span class="none" itemprop="price"> 4.99 </span>'
                  '<strong class="js__omnibus-price-gross price__inactive">7,99 zł</strong>'
                  '<p class="promo-time">Promocja trwa do 6 stycznia 2027</p>'
                  '<meta itemprop="priceCurrency" content="PLN"><link itemprop="availability" href="https://schema.org/InStock">')
        parse = lambda l,d: a.parse(l,d,"2027-01-02T03:05:00Z")
        item = parse(listing, detail)
        self.assertEqual((item.normal_price,item.promo_price,item.valid_until),("7.99","4.99","2027-01-06"))
        self.assertEqual(item.locations[0]["city_code"],"geonames:773569")
        self.assertFalse(item.is_countrywide)
        self.assertIsNone(parse(listing,detail.replace("6 stycznia","1 stycznia")))
        self.assertIsNone(parse(listing,detail.replace('<p class="promo-time">Promocja trwa do 6 stycznia 2027</p>',"")).valid_until)
        for bad in (detail.replace("InStock","OutOfStock"),detail.replace("4.99","4.98"),detail.replace("PLN","EUR"),
                    detail.replace("6 stycznia","unknown"),detail.replace(BASE+IMAGE,"https://other.example/img.jpg")):
            with self.assertRaises(ValueError):
                parse(listing,bad)
        for bad in (listing.replace(PATH,"/other"),listing.replace("szt.","kg"),listing.replace("9599","9598"),listing+listing):
            with self.assertRaises(ValueError):
                parse(bad,detail)
        for low in ("4,99","4,50","5,01"):
            self.assertIsNone(parse(listing.replace('price__inactive">7,99 zł</strong>',f'price__inactive">{low} zł</strong>'),
                                    detail.replace('price__inactive">7,99 zł</strong>',f'price__inactive">{low} zł</strong>')))

    def test_dht_explicit_empty_promotions_not_transport_error(self):
        from tooling.pretio_crawler.adapters.pl_dht import PlDhtAdapter, LISTING
        a = PlDhtAdapter()
        empty = f'<link rel="canonical" href="{LISTING}" /><body class="shop_product_promo shop_product_list"><div class="alert-info alert"><p>Nie znaleziono produktów spełniających podane kryteria.</p></div>'
        self.assertTrue(a.empty_listing(empty))
        self.assertIsNone(a.parse(empty, "", "8635", "2027-01-01T09:30:00Z"))
        for bad in ("", empty.replace(LISTING, "https://other.example/"),
                    empty.replace("shop_product_promo", "shop_product_search"),
                    empty+'<div data-product-id="123">', empty+'<a href="/pl/promotions/2">'):
            self.assertFalse(a.empty_listing(bad))
            with self.assertRaises(ValueError):
                a.parse(bad, "", "8635", "2027-01-01T09:30:00Z")

    def test_uchowanca_complete_promotion_pages_keep_present_products(self):
        from unittest.mock import patch
        from tooling.pretio_crawler.adapters.pl_uchowanca import PlUchowancaAdapter, LISTING
        a = PlUchowancaAdapter()
        def page(url, sku):
            return (f'<link rel="canonical" href="{url}" /><body class="shop_product_promo shop_product_list">'
                    f'<div data-product-id="{sku}" class="product product_view-extended s-grid-3 product-main-wrap product_with-lowest-price"></div>'
                    '<a href="/pl/promotions/2">2</a>')
        pages = {LISTING:page(LISTING, "42487"), LISTING+"/2":page(LISTING+"/2", "999")}
        module = "tooling.pretio_crawler.adapters.pl_uchowanca"
        with patch(module+".http_get_text", side_effect=lambda url: pages[url]), patch(module+".time.sleep"):
            self.assertEqual(set(a.promotion_pages()), {"42487"})
        pages[LISTING+"/2"] = "<html>temporarily unavailable</html>"
        with patch(module+".http_get_text", side_effect=lambda url: pages[url]), patch(module+".time.sleep"):
            with self.assertRaises(ValueError):
                a.promotion_pages()

    def test_uchowanca_exact_promo_card_detail_stock_and_omnibus(self):
        from tooling.pretio_crawler.adapters.pl_uchowanca import PlUchowancaAdapter, REVIEWED, BASE
        from html import escape
        a = PlUchowancaAdapter()
        for sku, (path, title, gtin, image, _) in REVIEWED.items():
            listing = (f'<div data-product-id="{sku}" class="product product_view-extended s-grid-3 product-main-wrap product_with-lowest-price">'
                       f'<a href="{path}"><span class="productname">{escape(title)}</span></a>'
                       f'<img data-src="{image.replace("_500_500/", "_300_300/")}?overlay=1">'
                       '<p><em>2,35 zł</em></p><p class="price__regular">Cena regularna: <del class="price__inactive">3,49 zł</del></p>'
                       '<strong class="price__inactive">3,49 zł</strong><form class="basket" action="/pl/basket/add/post" method="post">'
                       '<span class="unit">szt.</span><button class="addtobasket btn btn-red" type="submit"></button></form></div>')
            detail = (f'<meta property="og:title" content="{escape(title)}"><meta property="og:image" content="{BASE+image}">'
                      f'<meta itemprop="sku" content="{gtin}"><em class="main-price color">2,35 zł</em>'
                      '<p class="price__regular">Cena regularna: <del class="price__inactive">3,49 zł</del></p>'
                      '<span class="none" itemprop="price">2.35</span><strong class="js__omnibus-price-gross price__inactive">3,49 zł</strong>'
                      '<meta itemprop="priceCurrency" content="PLN"><link itemprop="availability" href="https://schema.org/InStock">')
            parse = lambda l, d: a.parse(l, d, sku, "2026-12-27T09:30:00Z")
            item = parse(listing, detail)
            self.assertEqual((item.id, item.normal_price, item.promo_price), ("obs24-uchowanca-pl-"+sku, "3.49", "2.35"))
            self.assertFalse(item.is_countrywide)
            self.assertEqual(item.locations[0]["city_code"], "geonames:3103402")
            for changed in (detail.replace(gtin, "wrong"), detail.replace(BASE+image, "https://other.example/x.png"),
                            detail.replace("InStock", "OutOfStock"), detail.replace("PLN", "EUR"), detail.replace("2.35", "2.36")):
                with self.assertRaises(ValueError):
                    parse(listing, changed)
            for changed in (listing.replace(path, "/other"), listing.replace("szt.", "kg"), listing+listing,
                            listing.replace("data-product-id", "data-other-id"), listing.replace("2,35", "2,36")):
                with self.assertRaises(ValueError):
                    parse(changed, detail)
            self.assertIsNone(parse(listing.replace('price__inactive">3,49 zł</strong>', 'price__inactive">2,29 zł</strong>'),
                                    detail.replace('price__inactive">3,49 zł</strong>', 'price__inactive">2,29 zł</strong>')))
            for low in ("2,35", "2,40", "3,59"):
                self.assertIsNone(parse(listing.replace('price__inactive">3,49 zł</strong>', f'price__inactive">{low} zł</strong>'),
                                        detail.replace('price__inactive">3,49 zł</strong>', f'price__inactive">{low} zł</strong>')))
            discounted = parse(listing.replace('price__inactive">3,49 zł</strong>', 'price__inactive">2,99 zł</strong>'),
                               detail.replace('price__inactive">3,49 zł</strong>', 'price__inactive">2,99 zł</strong>'))
            self.assertEqual(discounted.normal_price, "2.99")

    def test_uchowanca_follows_bounded_official_pagination(self):
        from tooling.pretio_crawler.adapters import pl_uchowanca as m
        a = m.PlUchowancaAdapter()
        def card(sku):
            return f'<div data-product-id="{sku}" class="product product_view-extended s-grid-3 product-main-wrap product_with-lowest-price"></div>'
        def page(n, content):
            url = m.LISTING if n == 1 else m.LISTING+"/"+str(n)
            return f'<link rel="canonical" href="{url}" /><body class="shop_product_promo shop_product_list">'+content
        first = page(1, card("42487")+'<a href="/pl/promotions/2">2</a><a href="https://evil.example/pl/promotions/3">bad</a>')
        second = page(2, card("43075")+'<a href="/pl/promotions/3">3</a><a href="/pl/promotions/1">1</a>')
        third = page(3,card("2266"))
        with patch.object(m, "http_get_text", side_effect=[first, second, third]) as get, patch.object(m.time, "sleep"):
            self.assertEqual(a.promotion_pages(), {"42487":first,"43075":second,"2266":third})
            self.assertEqual([call.args[0] for call in get.call_args_list], [m.LISTING, m.LISTING+"/2", m.LISTING+"/3"])
        with patch.object(m, "http_get_text", side_effect=[first, second, "missing"]), patch.object(m.time, "sleep"):
            with self.assertRaisesRegex(ValueError, "promotion page unrecognised"):
                a.promotion_pages()
        with patch.object(m, "http_get_text", return_value=page(1,card("2266")*2)), patch.object(m.time, "sleep"):
            with self.assertRaisesRegex(ValueError, "membership ambiguous"):
                a.promotion_pages()
        with patch.object(m, "http_get_text", return_value=first+'<a href="/pl/promotions/99">99</a>'), patch.object(m.time, "sleep"):
            with self.assertRaisesRegex(ValueError, "page budget exceeded"):
                a.promotion_pages()

    def test_cyk_penang_only_fixed_own_price_city_and_exact_sku(self):
        a = MyCykPenangAdapter()
        sku = "PG-11343"
        url = "https://www.cykfoodway.com/product-page/cheng-bai-zai"
        img = "https://static.wixstatic.com/media/a2369d_9bc74a1b69d2464b865a86cfe0062b93~mv2.jpg/v1/fit/w_500,h_500,q_90/file.jpg"
        row = {"sku":sku, "currency":"MYR", "isInStock":True, "options":[], "priceRange":None, "price":6, "comparePrice":4.8, "urlPart":"cheng-bai-zai"}
        def listing(r):
            return f'<a href="{url}">product</a><script type="application/json" id="wix-warmup-data">{json.dumps({"rows":[r]})}</script>'
        self.assertEqual(set(a.candidates(listing(row))), {sku})
        for changes in ({"sku":"KL-11343"}, {"isInStock":False}, {"priceRange":{}}, {"options":[1]}, {"comparePrice":5.9}, {"urlPart":"../other"}):
            self.assertEqual(a.candidates(listing({**row,**changes})), {})
        p = {"@type":"Product", "sku":sku, "name":"Cheng Bai Zai", "image":[{"contentUrl":img}], "offers":{"@type":"Offer","url":url,"priceCurrency":"MYR","price":"4.80","availability":"https://schema.org/InStock","seller":{"name":"CYK Foodway","sameAs":"https://www.cykfoodway.com"}}}
        pair = '<span data-hook="formatted-secondary-price" data-wix-original-price="MYR 6.00">MYR 6.00</span><span data-hook="formatted-primary-price" data-wix-price="MYR 4.80">MYR 4.80</span>'
        def parse(doc, markup=pair):
            return a.parse_product('<script type="application/ld+json">'+json.dumps(doc)+'</script><div data-hook="product-price">'+markup+'</div><div id="product-page-details-3"></div>',url,sku,"2026-12-26T03:00:00Z")
        item = parse(p)
        self.assertEqual((item.normal_price,item.promo_price,item.id),("6.00","4.80","obs24-cyk-my-pg-11343"))
        self.assertFalse(item.is_countrywide)
        self.assertEqual(item.locations[0]["city_code"],"geonames:1735106")
        self.assertIsNone(parse(p, pair+'<span data-hook="price-range-from">From</span>'))
        with self.assertRaises(ValueError):
            parse({**p,"sku":"PG-99999"})
        with self.assertRaises(ValueError):
            parse(p,pair.replace("4.80","4.90"))
        with self.assertRaises(ValueError):
            parse({**p,"image":[{"contentUrl":"https://wrong.example/item.jpg"}]})
        with self.assertRaises(ValueError):
            parse({**p,"offers":{**p["offers"],"seller":{"name":"Other","sameAs":"https://other.example"}}})
        self.assertIsNone(parse({**p,"offers":{**p["offers"],"availability":"https://schema.org/OutOfStock"}}))

    def test_super10_only_explicit_active_member_prices_and_exact_images(self):
        adapter = ClSuper10Adapter()
        ean = "7842216000190"
        row = {"ean": ean, "name": "Arroz", "description": "1 kg",
               "category": "A LUKA", "price": "$1.240", "offer-price": "$1.000",
               "date": "23.09.2026 al 06.01.2027"}
        def image(sku, url=None):
            return {"fields": {"ean": sku, "imagen": {"fields": {"file": {
                "url": url or f"//images.ctfassets.net/63tonbtz0lhl/asset/abcdef/{sku}.webp",
                "fileName": f"{sku}.webp"}}}}}
        def render(rows, images, heading=HEADING):
            page = {"titulo": heading, "productos": {"offers": rows}, "imagenesProductos": images}
            return f'<h1>{heading}</h1><script id="__NEXT_DATA__">{json.dumps({"props": {"pageProps": {"page": page}}})}</script>'
        def parse(rows, images, heading=HEADING):
            return adapter.parse_html(render(rows, images, heading), today=date(2026, 12, 25),
                locations=canonical_country_location(REPO_ROOT, "CL"), observed_at="2026-12-25T01:00:00Z")
        valid = parse([row], [image(ean)])
        self.assertEqual(len(valid), 1)
        offer = valid[0]
        self.assertTrue(offer.is_countrywide)
        self.assertIn("RUT de socio", offer.product_name)
        self.assertEqual((offer.normal_price, offer.promo_price, offer.valid_until), ("1240", "1000", "2027-01-06"))
        for patch_data in (
            {"offer-price": "2x $1.000"}, {"price": "-"}, {"offer-price": "$1.230"},
            {"date": "26.12.2026 al 06.01.2027"}, {"date": "23.09.2026 al 24.12.2026"},
            {"date": "bad"}, {"category": "CERVEZAS"}, {"name": "Oferta exclusiva Unipay"},
        ):
            self.assertEqual(parse([dict(row, **patch_data)], [image(ean)]), [])
        self.assertEqual(parse([row, dict(row, price="$1.500")], [image(ean)]), [])
        self.assertEqual(parse([row], [image(ean), image(ean)]), [])
        self.assertEqual(parse([row], [image(ean, "//images.ctfassets.net/63tonbtz0lhl/asset/abcdef/no-image.jpg")]), [])
        self.assertEqual(parse([row], [image(ean, "//evil.example/63tonbtz0lhl/asset/abcdef/" + ean + ".webp")]), [])
        self.assertEqual(parse([row], [image(ean)], "Other promotion"), [])
        with patch("tooling.pretio_crawler.adapters.cl_super10.http_get_text", return_value=render([row], [image(ean)])), \
             patch("tooling.pretio_crawler.adapters.cl_super10._image_live", return_value=False):
            self.assertEqual(adapter.fetch(REPO_ROOT, date(2026, 12, 25)), [])

    def test_guardian_parses_discounts_cleans_seo_name_and_skips_expired(self):
        adapter = IdGuardianAdapter()
        locs = canonical_country_location(REPO_ROOT, "ID")
        raw = [
            {
                "name": "Selsun 7 Herbals Shampoo 120ml | Anti Ketombe | Promo",
                "sku": "3130890",
                "url_key": "selsun-7-herbals-shampoo-120ml-p-3130890",
                "special_from_date": "2026-12-01 00:00:00",
                "special_to_date": "2026-12-31 00:00:00",
                "small_image": {"url": "https://guardianindonesia.co.id/media/a.jpg"},
                "price_range": {
                    "minimum_price": {
                        "regular_price": {"value": 58000, "currency": "IDR"},
                        "final_price": {"value": 43500, "currency": "IDR"},
                        "discount": {"percent_off": 25},
                    }
                },
            },
            {
                "name": "Expired Item 50ml",
                "sku": "9999999",
                "url_key": "expired-item",
                "special_from_date": "2026-11-01 00:00:00",
                "special_to_date": "2026-12-01 00:00:00",
                "small_image": {"url": "https://guardianindonesia.co.id/media/b.jpg"},
                "price_range": {
                    "minimum_price": {
                        "regular_price": {"value": 50000, "currency": "IDR"},
                        "final_price": {"value": 30000, "currency": "IDR"},
                        "discount": {"percent_off": 40},
                    }
                },
            },
            {
                "name": "No Discount Item",
                "sku": "8888888",
                "url_key": "no-discount",
                "small_image": {"url": "https://guardianindonesia.co.id/media/c.jpg"},
                "price_range": {
                    "minimum_price": {
                        "regular_price": {"value": 20000, "currency": "IDR"},
                        "final_price": {"value": 20000, "currency": "IDR"},
                        "discount": {"percent_off": 0},
                    }
                },
            },
        ]
        offers = adapter.parse_items(
            raw,
            locations=locs,
            today=date(2026, 12, 6),
            observed_at="2026-12-06T14:00:00Z",
        )
        self.assertEqual(len(offers), 1)
        o = offers[0]
        self.assertEqual(o.product_name, "Selsun 7 Herbals Shampoo 120ml")
        self.assertEqual(o.package_size, "120ml")
        self.assertEqual(o.normal_price, "58000")
        self.assertEqual(o.promo_price, "43500")
        self.assertEqual(o.valid_until, "2026-12-31")
        self.assertTrue(o.is_countrywide)

    def test_tiptop_parses_regional_offer_with_barcode_and_excludes_v1(self):
        adapter = IdTipTopAdapter()
        locs = rawamangun_location(REPO_ROOT)
        raw = [
            {
                "_id": "prod1",
                "name": "FAVOUR PRESTIGE TISU WAJAH 50LBR",
                "main_image": {"large_image": "https://assets.tiptop.co.id/01286410101a.jpg"},
                "info_product": {
                    "pricing_stock": [
                        {
                            "name": "50LBR",
                            "image": "",
                            "pricing_stock_outlet": [
                                {
                                    "outlet_id": OUTLET_ID,
                                    "stock": "15",
                                    "available_stock": True,
                                    "price": 5375,
                                    "special_price": 2425,
                                    "special_from_date": "2026-12-01T00:00:00.000Z",
                                    "special_to_date": "2026-12-15T00:00:00.000Z",
                                    "sku": "01286410101",
                                    "external_barcode": "8993163505036",
                                }
                            ],
                        }
                    ]
                },
            }
        ]
        offers = adapter.parse_products(
            raw,
            outlet_id=OUTLET_ID,
            outlet_slug="rawamangun",
            promo_valid_from="2026-12-01",
            promo_valid_until="2026-12-15",
            locations=locs,
            today=date(2026, 12, 6),
            observed_at="2026-12-06T14:00:00Z",
        )
        self.assertEqual(len(offers), 1)
        o = offers[0]
        self.assertFalse(o.is_countrywide)
        self.assertEqual(o.barcode, "8993163505036")
        self.assertEqual(o.normal_price, "5375")
        self.assertEqual(o.promo_price, "2425")
        self.assertEqual(len(o.locations), 1)
        self.assertEqual(o.locations[0]["city_code"], "31.75")
        self.assertIn("min. belanja Rp150.000", o.product_name)
        multi = deepcopy(raw)
        multi[0]["info_product"]["pricing_stock"].append(deepcopy(multi[0]["info_product"]["pricing_stock"][0]))
        self.assertEqual(adapter.parse_products(multi, outlet_id=OUTLET_ID,
                         outlet_slug="rawamangun", promo_valid_from="2026-12-01",
                         promo_valid_until="2026-12-15", locations=locs,
                         today=date(2026, 12, 6), observed_at="2026-12-06T14:00:00Z"), [])
        for changes in (
            {"available_stock": None}, {"stock": "0"},
            {"special_from_date": "2026-12-07"}, {"special_from_date": None},
            {"special_to_date": "2026-12-05"}, {"special_to_date": None},
            {"outlet_id": "wrong"}, {"sku": "99999"}, {"special_price": None},
        ):
            bad = deepcopy(raw)
            bad[0]["info_product"]["pricing_stock"][0]["pricing_stock_outlet"][0].update(changes)
            self.assertEqual(adapter.parse_products(bad, outlet_id=OUTLET_ID,
                             outlet_slug="rawamangun", promo_valid_from="2026-12-01",
                             promo_valid_until="2026-12-15", locations=locs,
                             today=date(2026, 12, 6), observed_at="2026-12-06T14:00:00Z"), [], changes)

    def test_tiptop_rejects_wrong_outlet_and_member_promotions(self):
        with patch("tooling.pretio_crawler.adapters.id_tiptop.http_get_json",
                   return_value={"data": [{"_id": "wrong", "name": "Rawamangun"}]}):
            with self.assertRaises(RuntimeError):
                IdTipTopAdapter()._pick_outlet()
        self.assertTrue(_regular_catalog("PROMO KATALOG 16 DES"))
        self.assertTrue(_regular_catalog("PROMO JSM 24 DES"))
        self.assertFalse(_regular_catalog("PROMO KATALOG MEMBER"))
        self.assertFalse(_regular_catalog("PROMO DERMA ANGEL"))

    def test_aldi_nord_filters_uvp_and_keeps_own_price_cuts(self):
        adapter = DeAldiNordAdapter()
        locs = canonical_country_location(REPO_ROOT, "DE")
        sample_html = """
        <div class="product-tile">
          <img data-testid="image" src="https://s7g10.scene7.com/is/image/aldinord/1" />
          <p data-testid="brand-name">LA VIE</p>
          <h2 data-testid="product-name">Speisekartoffeln</h2>
          <span data-testid="tag-current-price-amount">1.49<sup>**</sup></span>
          <span data-testid="tag-cross-price-label"><span>2.49</span></span>
          <span data-testid="tag-sales-unit">1,5-kg-Netz</span>
          <a href="https://www.aldi-nord.de/produkt/speisekartoffeln-1041207.html">x</a>
        </div>
        <div class="product-tile">
          <img data-testid="image" src="https://s7g10.scene7.com/is/image/aldinord/2" />
          <h2 data-testid="product-name">UVP Jogurt</h2>
          <span data-testid="tag-current-price-amount">0.35</span>
          <span data-testid="tag-cross-price-strike-label">UVP</span>
          <span data-testid="tag-cross-price-label"><span>0.89</span></span>
          <a href="https://www.aldi-nord.de/produkt/jogurt-999.html">x</a>
        </div>
        """
        product = {
            "productSlug": "speisekartoffeln-1041207", "isAvailable": True,
            "isComingSoon": False, "isRecall": False,
            "currentPrice": {"priceValue": 1.49, "strikePrice": {"strikePriceValue": 2.49}},
            "promotionPrices": [{"priceValue": 1.49, "strikePrice": {"strikePriceValue": 2.49},
                                 "validFromLocalDate": "2026-12-01", "validUntilLocalDate": "2026-12-06"}],
        }
        def page(metadata):
            api = [["OFFER_GET", {"req": {"week": "current"}, "res": {"algoliaDataMap": {
                "1041207": metadata, "999": {**metadata, "productSlug": "jogurt-999"}
            }}}]]
            return sample_html + '<script id="__NEXT_DATA__" type="application/json">' + json.dumps(
                {"props": {"pageProps": {"apiData": json.dumps(api)}}}
            ) + '</script>'
        offers = adapter.parse_html(
            page(product), locations=locs, observed_at="2026-12-06T14:00:00Z"
        )
        self.assertEqual(len(offers), 1)
        self.assertEqual(offers[0].valid_from, "2026-12-01")
        self.assertEqual(offers[0].valid_until, "2026-12-06")
        self.assertEqual(adapter.parse_html(page(product), locations=locs, observed_at="2026-12-06T23:00:00Z"), [])
        self.assertEqual(adapter.parse_html(page(product), locations=locs, observed_at="2026-11-30T22:00:00Z"), [])
        self.assertEqual(adapter.parse_html(page({**product, "currentPrice": {"priceValue": 2.49}}), locations=locs, observed_at="2026-12-06T14:00:00Z"), [])
        self.assertEqual(adapter.parse_html(page({**product, "isAvailable": False}), locations=locs, observed_at="2026-12-06T14:00:00Z"), [])
        self.assertEqual(adapter.parse_html(page({**product, "promotionPrices": []}), locations=locs, observed_at="2026-12-06T14:00:00Z"), [])
        with self.assertRaises(ValueError):
            adapter.parse_html(sample_html, locations=locs, observed_at="2026-12-06T14:00:00Z")
        self.assertEqual(offers[0].product_name, "Speisekartoffeln")
        self.assertEqual(offers[0].normal_price, "2.49")
        self.assertEqual(offers[0].promo_price, "1.49")

    @staticmethod
    def _lidl_store_fixture(country="CH", start_day="2026-12-05", end_day="2026-12-11"):
        from datetime import datetime, time
        from zoneinfo import ZoneInfo
        zone = "Europe/Zurich" if country == "CH" else "Europe/Belgrade"
        start = int(datetime.combine(date.fromisoformat(start_day), time(0), ZoneInfo(zone)).timestamp())
        end = int(datetime.combine(date.fromisoformat(end_day), time(23,59,59), ZoneInfo(zone)).timestamp())
        return {"store": True, "timezoneId": zone, "storeStartDate": start, "storeEndDate": end,
                "stockAvailability": {"badgeInfoV2": [{"validFrom": start, "validUntil": end,
                    "badges": [{"type": "IN_STORE_TODAY_DATE_RANGE"}]}]}}

    def test_lidl_schwarz_parses_data_grid_data_and_skips_uvp(self):
        adapter = make_ch_lidl_adapter()
        locs = canonical_country_location(REPO_ROOT, "CH")
        item_ok = json.dumps(
            {
                **self._lidl_store_fixture(),
                "productId": 10062852,
                "fullTitle": "Romatomaten",
                "canonicalUrl": "/p/de-CH/romatomaten/p10062852",
                "image": "https://imgproxy-retcat.assets.schwarz/sample.png",
                "price": {
                    "price": 1.89,
                    "packaging": {"text": "500 g"},
                    "currencyCode": "CHF",
                    "discount": {"deletedPrice": 2.45, "fromRecommendedPrice": False},
                },
            }
        ).replace('"', "&quot;")
        item_uvp = json.dumps(
            {
                **self._lidl_store_fixture(),
                "productId": 99999999,
                "fullTitle": "UVP Toaster",
                "canonicalUrl": "/p/de-CH/toaster/p99999999",
                "image": "https://imgproxy-retcat.assets.schwarz/uvp.png",
                "price": {
                    "price": 19.99,
                    "currencyCode": "CHF",
                    "discount": {"deletedPrice": 39.99, "fromRecommendedPrice": True, "isRecommendedPrice": True},
                },
            }
        ).replace('"', "&quot;")
        sample = f'<div data-grid-data="{item_ok}"></div><div data-grid-data="{item_uvp}"></div>'
        offers = adapter.parse_html(
            sample, locations=locs, observed_at="2026-12-06T15:46:00Z"
        )
        self.assertEqual(len(offers), 1)
        self.assertEqual(offers[0].product_name, "Romatomaten")
        self.assertEqual(offers[0].normal_price, "2.45")
        self.assertEqual(offers[0].promo_price, "1.89")
        self.assertEqual(offers[0].currency, "CHF")
        self.assertEqual((offers[0].valid_from, offers[0].valid_until), ("2026-12-05", "2026-12-11"))


    def test_lidl_ch_refreshes_home_and_nuts_category_without_future_offers(self):
        from html import escape
        adapter = make_ch_lidl_adapter()
        def card(pid, title, start, end):
            item = {**self._lidl_store_fixture("CH", start, end),
                    "productId": pid, "fullTitle": title,
                    "canonicalUrl": f"/p/de-CH/sample/p{pid}",
                    "image": f"https://www.lidl.ch/assets/{pid}.png",
                    "price": {"price": 2.49, "currencyCode": "CHF",
                              "discount": {"deletedPrice": 2.99, "fromRecommendedPrice": False}}}
            return '<div data-grid-data="' + escape(json.dumps(item), quote=True) + '"></div>'
        home = card(10064018, "Home offer", "2026-12-23", "2026-12-29")
        nuts = card(10063960, "Cashew kernels", "2026-12-23", "2026-12-29")
        future = card(10064224, "Mini nut mix", "2026-12-30", "2027-01-06")
        with patch("tooling.pretio_crawler.adapters.lidl_schwarz.http_get_text",
                   side_effect=[home, home + nuts + future]) as get, \
             patch("tooling.pretio_crawler.adapters.lidl_schwarz.utc_now_iso",
                   return_value="2026-12-29T03:30:00Z"), \
             patch("tooling.pretio_crawler.adapters.lidl_schwarz._image_live", return_value=True):
            offers = adapter.fetch(REPO_ROOT, date(2026, 12, 29))
        self.assertEqual([call.args[0] for call in get.call_args_list],
                         ["https://www.lidl.ch/de", "https://www.lidl.ch/h/de-CH/trockenobst-nuesse/h10096210"])
        self.assertEqual({o.product_name for o in offers}, {"Home offer", "Cashew kernels"})
        self.assertEqual(len(offers), 2)

    def test_lidl_schwarz_rejects_future_stale_and_mismatched_badges(self):
        from html import escape
        from tooling.pretio_crawler.adapters.lidl_schwarz import make_rs_lidl_adapter
        adapter = make_rs_lidl_adapter()
        locs = canonical_country_location(REPO_ROOT, "RS")
        item = {**self._lidl_store_fixture("RS", "2026-12-31", "2027-01-06"),
                "productId": 11000539, "fullTitle": "Rice", "canonicalUrl": "/p/rice/p11000539",
                "image": "https://www.lidl.rs/assets/example.png",
                "price": {"price": 159.99, "currencyCode": "RSD",
                          "discount": {"deletedPrice": 198.49, "fromRecommendedPrice": False}}}
        parse = lambda x, now: adapter.parse_html('<div data-grid-data="' + escape(json.dumps(x), quote=True) + '"></div>',
                                                  locations=locs, observed_at=now)
        self.assertEqual(parse(item, "2026-12-28T21:34:00Z"), [])
        self.assertEqual(parse(item, "2026-12-30T22:59:59Z"), [])
        self.assertEqual(parse(item, "2027-01-06T23:00:00Z"), [])
        self.assertEqual(parse(item, "2026-12-30T23:00:00Z")[0].valid_until, "2027-01-06")
        for bad in ({**item, "store": False}, {**item, "storeEndDate": None},
                    {**item, "timezoneId": "UTC"}, {**item, "stockAvailability": {}}):
            self.assertEqual(parse(bad, "2026-12-31T01:00:00Z"), [])

    def test_lidl_ch_keeps_multibuy_condition_only_with_matching_pack_quantity(self):
        adapter = make_ch_lidl_adapter()
        locs = canonical_country_location(REPO_ROOT, "CH")
        item = {
            **self._lidl_store_fixture(),
            "productId": 10063369,
            "fullTitle": "Example retailer bundle",
            "canonicalUrl": "/p/de-CH/example/p10063369",
            "image": "https://imgproxy-retcat.assets.schwarz/sample.png",
            "multipack": False,
            "price": {
                "price": 31.96,
                "currencyCode": "CHF",
                "discount": {"deletedPrice": 47.94, "fromRecommendedPrice": False, "discountText": "4+2\u00a0gratis"},
            },
        }
        for description, expected in [
            ("<ul><li>Pro 6 x 0,75 l</li><li>Einzelflasche = 7.99</li></ul>",
             "6 × 0,75 l (4+2 gratis)"),
            ("<ul><li>Pro 4 x 0,75 l</li></ul>", None),
            ("<ul><li>Einzelflasche = 7.99</li></ul>", None),
        ]:
            with self.subTest(description=description):
                item["keyfacts"] = {"description": description}
                attr = json.dumps(item).replace('"', "&quot;")
                offers = adapter.parse_html(
                    f'<div data-grid-data="{attr}"></div>',
                    locations=locs, observed_at="2026-12-10T12:00:00Z",
                )
                if expected is None:
                    self.assertEqual(offers, [])
                else:
                    self.assertEqual(len(offers), 1)
                    self.assertEqual(offers[0].package_size, expected)
                    self.assertEqual(offers[0].promo_price, "31.96")
                    self.assertEqual(offers[0].normal_price, "47.94")


class DualFeedBuilderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pretio_crawler_test_"))
        shutil.copytree(REPO_ROOT / "pretio", self.tmp / "pretio")
        shutil.copytree(REPO_ROOT / "tooling/pretio_public_content", self.tmp / "tooling/pretio_public_content")
        # Normalize existing v1 highlight JSON line endings to LF so SHA-256 matches on Windows.
        for p in (self.tmp / "pretio/promos/highlights").glob("*.json"):
            p.write_bytes(p.read_bytes().replace(b"\r\n", b"\n"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_dual_builder_routes_national_to_v1_v2_and_regional_only_to_v2(self):
        guardian = IdGuardianAdapter().parse_items(
            [
                {
                    "name": "Selsun Shampoo 120ml",
                    "sku": "3130890",
                    "url_key": "selsun-shampoo-120ml",
                    "special_from_date": "2026-12-01",
                    "special_to_date": "2026-12-31",
                    "small_image": {"url": "https://guardianindonesia.co.id/media/a.jpg"},
                    "price_range": {
                        "minimum_price": {
                            "regular_price": {"value": 58000, "currency": "IDR"},
                            "final_price": {"value": 43500, "currency": "IDR"},
                        }
                    },
                }
            ],
            locations=canonical_country_location(self.tmp, "ID"),
            today=date(2026, 12, 6),
            observed_at="2026-12-06T14:00:00Z",
        )
        tiptop = IdTipTopAdapter().parse_products(
            [
                {
                    "_id": "p1",
                    "name": "FAVOUR TISU 50LBR",
                    "main_image": {"large_image": "https://assets.tiptop.co.id/01286410101a.jpg"},
                    "info_product": {
                        "pricing_stock": [
                            {
                                "name": "50LBR",
                                "image": "",
                                "pricing_stock_outlet": [
                                    {
                                        "outlet_id": OUTLET_ID,
                                        "stock": "15",
                                        "available_stock": True,
                                        "price": 5375,
                                        "special_price": 2425,
                                        "special_from_date": "2026-12-01",
                                        "special_to_date": "2026-12-15",
                                        "sku": "01286410101",
                                        "external_barcode": "8993163505036",
                                    }
                                ],
                            }
                        ]
                    },
                }
            ],
            outlet_id=OUTLET_ID,
            outlet_slug="rawamangun",
            promo_valid_from="2026-12-01",
            promo_valid_until="2026-12-15",
            locations=rawamangun_location(self.tmp),
            today=date(2026, 12, 6),
            observed_at="2026-12-06T14:00:00Z",
        )
        results = [
            AdapterResult("id_guardian", "ID", "guardian-id-country", "Guardian", "ok", guardian),
            AdapterResult("id_tiptop", "ID", "tiptop-location-live", "TIP TOP", "ok", tiptop),
            # Simulate a failing German adapter: existing non-expired DE v1 items must survive!
            AdapterResult("de_aldi_nord", "DE", "aldi-nord-de-country", "ALDI Nord", "error", [], "timeout"),
        ]
        def existing_ids(relative, replacing):
            doc = json.loads((self.tmp / relative).read_bytes())
            return {x["id"] for x in doc["items"] if x["retailer"] not in replacing and
                    (not x.get("valid_until") or x["valid_until"] >= "2026-12-06")}

        v1_path = "pretio/promos/highlights/ID.json"
        v2_path = "pretio/promos/highlights/v2/ID.json"
        before_v1 = existing_ids(v1_path, {"Guardian"})
        before_v2 = existing_ids(v2_path, {"Guardian", "TIP TOP"})
        report = apply_crawler_results(self.tmp, results, as_of=date(2026, 12, 6))
        v1_ids = {x["id"] for x in json.loads((self.tmp / v1_path).read_bytes())["items"]}
        v2_ids = {x["id"] for x in json.loads((self.tmp / v2_path).read_bytes())["items"]}
        self.assertEqual(v1_ids, before_v1 | {guardian[0].id})  # No regional TIP TOP in v1.
        self.assertEqual(v2_ids, before_v2 | {guardian[0].id, tiptop[0].id})
        self.assertGreater(report["v1"]["DE"]["after"], 0)  # Preserved on error!

        v2_check = validate_live_v2(self.tmp, as_of=date(2026, 12, 6))
        self.assertEqual(v2_check["status"], "VALID_V2")
        self.assertEqual(v2_check["countries"]["ID"]["items"], len(v2_ids))

    def test_refresh_does_not_remove_other_catalog_of_same_retailer(self):
        from tooling.pretio_crawler.builder import _write_json_lf
        root = self.tmp / "pretio/promos/highlights"
        locs = canonical_country_location(self.tmp, "CH")
        preserved = CrawledOffer(
            id="test-lidl-other-catalog", catalog_id="lidl-ch-country",
            retailer="Lidl Schweiz", country="CH", product_name="Test assortment item",
            normal_price="2.99", promo_price="1.99", currency="CHF",
            image_url="https://sortiment.lidl.ch/media/catalog/product/test.jpg",
            source_url="https://sortiment.lidl.ch/de/test-product",
            observed_at="2026-12-06T14:00:00Z", locations=locs,
        )
        refreshed = CrawledOffer(
            id="test-lidl-new", catalog_id="lidl-ch-online-offers",
            retailer="Lidl Schweiz", country="CH", product_name="Test weekly item",
            normal_price="4.99", promo_price="3.99", currency="CHF",
            image_url="https://www.lidl.ch/media/test.jpg",
            source_url="https://www.lidl.ch/p/de-CH/test",
            observed_at="2026-12-06T14:00:00Z", locations=locs,
        )
        for path, item in [(root / "CH.json", preserved.to_v1_dict()),
                           (root / "v2/CH.json", preserved.to_v2_dict())]:
            feed = json.loads(path.read_bytes())
            feed["items"] = [x for x in feed["items"] if x["catalog_id"] != "lidl-ch-country"]
            feed["items"].append(item)
            _write_json_lf(path, feed)
        apply_crawler_results(
            self.tmp,
            [AdapterResult("ch_lidl", "CH", "lidl-ch-online-offers", "Lidl Schweiz", "ok", [refreshed])],
            as_of=date(2026, 12, 6),
        )
        for path in [root / "CH.json", root / "v2/CH.json", root / "global/CH.json"]:
            rows = json.loads(path.read_bytes())["items"]
            self.assertIn(preserved.id, {x["id"] for x in rows})
            self.assertEqual([x["id"] for x in rows if x["catalog_id"] == "lidl-ch-online-offers"], [refreshed.id])

    def test_cap_reserves_catalog_coverage_without_increasing_retailer_limit(self):
        fresh = [{"id": f"offer-{i}", "retailer": "Lidl", "catalog_id": "weekly"} for i in range(20)]
        other = {"id": "assortment-item", "retailer": "Lidl", "catalog_id": "assortment"}
        result = _cap_items(fresh + [other])
        self.assertEqual(len(result), 20)
        self.assertIn(other, result)
        self.assertEqual(result[:-1], fresh[:19])



class MyzaayAdapterTest(unittest.TestCase):
    def fixture(self):
        from tooling.pretio_crawler.adapters.mm_myzaay import BASE
        h="milla-sweetened-flavoured-milk-180ml-4pcs"
        d={"vendor":"MyZAAY Supermarket","handle":h,"url":"/products/"+h,"title":"Milla Sweetened Flavoured Milk 180ml*4pcs",
           "available":True,"price":365000,"compare_at_price":975000,"price_varies":False,
           "compare_at_price_varies":False,"requires_selling_plan":False,
           "featured_image":"//cdn.shopify.com/s/files/1/0521/4863/3751/products/Millamilk180x4pc.jpg?v=1646038503",
           "variants":[{"id":41798077776023,"available":True,"title":"Default Title","option1":"Default Title",
                        "option2":None,"option3":None,"price":365000,"compare_at_price":975000,
                        "requires_selling_plan":False,"quantity_price_breaks":[],
                        "quantity_rule":{"min":1,"max":None,"increment":1}}]}
        offer={"@type":"Offer","url":"/products/"+h+"?variant=41798077776023","price":3650,
               "priceCurrency":"MMK","availability":"https://schema.org/InStock"}
        pd={"@type":"Product","url":"/products/"+h,"brand":{"name":"MyZAAY Supermarket"},"offers":[offer]}
        return d,'<script type="application/ld+json">'+json.dumps(pd)+'</script>',BASE+"/products/"+h

    def test_fixed_minor_unit_price_and_scope(self):
        from tooling.pretio_crawler.adapters.mm_myzaay import MmMyzaayAdapter, CITY, candidates
        d,page,url=self.fixture()
        self.assertEqual(candidates({"products":[d]}),[url])
        row=MmMyzaayAdapter().parse(d,page,url,"2026-12-26T10:00:00Z")
        self.assertEqual((row.normal_price,row.promo_price,row.currency),("9750","3650","MMK"))
        self.assertEqual(row.locations,[CITY])
        self.assertIsNone(row.valid_until)
        self.assertFalse(row.is_countrywide)
        for old,new in [("MMK","USD"),("variant=41798077776023","variant=456"),("3650","3000")]:
            with self.assertRaises(ValueError):
                MmMyzaayAdapter().parse(d,page.replace(old,new),url,"2026-12-26T10:00:00Z")
        for field,value in [("featured_image","https://evil.example/product.jpg"),("featured_image","https://cdn.shopify.com/s/files/1/0521/4863/3751/files/old-promo.jpg?v=123"),("price_varies",True)]:
            with self.assertRaises(ValueError):
                MmMyzaayAdapter().parse(dict(d,**{field:value}),page,url,"2026-12-26T10:00:00Z")
        with self.assertRaises(ValueError):
            MmMyzaayAdapter().parse(dict(d,title="Buy 2 Get 1 Free"),page,url,"2026-12-26T10:00:00Z")
        self.assertIsNone(MmMyzaayAdapter().parse(dict(d,available=False,variants=[dict(d["variants"][0],available=False)]),page,url,"2026-12-26T10:00:00Z"))

    def test_prior_retained_on_network_uncertainty(self):
        from tooling.pretio_crawler.adapters.mm_myzaay import MmMyzaayAdapter, CITY, LISTING
        from unittest.mock import patch
        from tempfile import TemporaryDirectory
        d,page,url=self.fixture()
        adapter=MmMyzaayAdapter()
        row=adapter.parse(d,page,url,"2026-12-26T10:00:00Z").to_v2_dict()
        with TemporaryDirectory() as temp:
            root=Path(temp)
            catalog=root/"pretio/promos/catalog_app.json"
            feed=root/"pretio/promos/highlights/global/MM.json"
            feed.parent.mkdir(parents=True)
            catalog.write_text(json.dumps({"items":[{"id":adapter.catalog_id,"url":LISTING,"locations":[CITY]}]}))
            feed.write_text(json.dumps({"items":[row]}))
            def fetch(u):
                if u.startswith(LISTING):
                    # Prior URL is deliberately absent in the listing.
                    return json.dumps({"products":[{"vendor":"Other"}]})
                if u==url+".js":
                    return json.dumps(d)
                if u==url:
                    return page
                raise AssertionError(u)
            module="tooling.pretio_crawler.adapters.mm_myzaay"
            with patch(module+".http_get_text",side_effect=fetch),patch(module+"._image_live",return_value=True):
                out=adapter.fetch(root,date.today())
                self.assertEqual([o.id for o in out],[row["id"]])
            with patch(module+".http_get_text",side_effect=fetch),patch(module+"._image_live",return_value=False):
                with self.assertRaises(ValueError):
                    adapter.fetch(root,date.today())



class CosmeticcaAdapterTest(unittest.TestCase):
    def fixture(self):
        from tooling.pretio_crawler.adapters.iq_cosmeticca import BASE, REVIEWED
        handle = next(iter(REVIEWED))
        ident, vid, sku, title, asset, _, _ = REVIEWED[handle]
        url=BASE+"/en/products/"+handle
        image=BASE+"/cdn/shop/files/"+asset
        v={"id":vid,"sku":sku,"title":"Default Title","option1":"Default Title",
           "option2":None,"option3":None,"available":True,"price":187500,
           "compare_at_price":375000,"requires_selling_plan":False,"quantity_price_breaks":[],
           "quantity_rule":{"min":1,"max":None,"increment":1}}
        d={"vendor":"cosmeticca-iraq","handle":handle,"url":"/en/products/"+handle,"title":title,
           "available":True,"price":187500,"compare_at_price":375000,"price_varies":False,
           "compare_at_price_varies":False,"requires_selling_plan":False,
           "featured_image":"//cdn.shopify.com/s/files/1/0608/8851/4691/files/"+asset,"variants":[v]}
        offer={"sku":sku,"url":url+f"?variant={vid}","image":image,"priceCurrency":"IQD",
               "price":1875,"availability":"https://schema.org/InStock"}
        product={"@type":"Product","url":url,"sku":sku,"name":title,
                 "brand":{"name":"cosmeticca-iraq"},"image":[image],
                 "offers":{"@type":"AggregateOffer","priceCurrency":"IQD","offers":[offer]}}
        return d,'<script type="application/ld+json">'+json.dumps(product)+'</script>',handle

    def test_exact_variant_and_offer_evidence(self):
        from tooling.pretio_crawler.adapters.iq_cosmeticca import IqCosmeticcaAdapter, LOCATION
        d,page,handle=self.fixture()
        adapter=IqCosmeticcaAdapter()
        observed="2026-12-26T12:00:00Z"
        row=adapter.parse(d,page,handle,observed)
        self.assertEqual((row.id,row.normal_price,row.promo_price,row.currency),
                         ("obs24-cosmeticca-iq-flamingo-razors","3750","1875","IQD"))
        self.assertEqual(row.locations,[LOCATION])
        self.assertEqual(row.observed_at,observed)
        self.assertIsNone(row.valid_until)
        for old,new in [("IQD","USD"),("variant=45295039971459","variant=1"),
                        ("1875","1700"),("InStock","OutOfStock")]:
            with self.assertRaises(ValueError):
                adapter.parse(d,page.replace(old,new),handle,observed)
        for key,value in [("featured_image","//evil.example/img.jpg"),("price_varies",True),
                          ("requires_selling_plan",True),("vendor","other")]:
            with self.assertRaises(ValueError):
                adapter.parse(dict(d,**{key:value}),page,handle,observed)
        self.assertIsNone(adapter.parse(dict(d,available=False,variants=[dict(d["variants"][0],available=False)]),page,handle,observed))

    def test_prior_catalog_unknown_or_network_error_is_not_partial_success(self):
        from tooling.pretio_crawler.adapters.iq_cosmeticca import IqCosmeticcaAdapter, LOCATION, LISTING
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        adapter=IqCosmeticcaAdapter()
        d,page,handle=self.fixture()
        row=adapter.parse(d,page,handle,"2026-12-26T12:00:00Z").to_v2_dict()
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            feed=root/"pretio/promos/highlights/global/IQ.json"
            feed.parent.mkdir(parents=True)
            catalog=root/"pretio/promos/catalog_app.json"
            catalog.write_text(json.dumps({"items":[{"id":adapter.catalog_id,"locations":[LOCATION],"url":LISTING}]}))
            feed.write_text(json.dumps({"items":[row]}))
            module="tooling.pretio_crawler.adapters.iq_cosmeticca"
            with patch(module+".http_get_text",side_effect=OSError("unavailable")):
                with self.assertRaises(OSError):
                    adapter.fetch(root,date.today())
            feed.write_text(json.dumps({"items":[dict(row,id="unreviewed")]}))
            with patch(module+".http_get_text") as fetch:
                with self.assertRaises(ValueError):
                    adapter.fetch(root,date.today())
                fetch.assert_not_called()


class LezzetkapimdaAdapterTest(unittest.TestCase):
    def fixture(self):
        from urllib.parse import unquote
        from tooling.pretio_crawler.adapters.tr_lezzetkapimda import BASE, APP_ID, REVIEWED
        ident = next(iter(REVIEWED))
        url,pid,vid,title,sku,image,_,_ = REVIEWED[ident]
        slug = unquote(url.split("/product-page/", 1)[1])
        inventory = {"status": "in_stock"}
        variant = {"id":vid,"sku":sku or None,"isVisible":True,"optionsSelections":[],
                   "availableForPreOrder":False,"subscriptionPlans":{"list":[]},
                   "automaticDiscount":None,"surcharge":0,"inventory":inventory.copy(),
                   "price":2870,"comparePrice":2700,"hasDiscount":True}
        product = {"id":pid,"name":title,"sku":sku,"urlPart":slug,"currency":"TRY",
                   "isVisible":True,"productType":"physical","options":[],"customTextFields":[],
                   "fileFields":[],"subscriptionPlans":{"list":[],"oneTimePurchase":None},
                   "productItems":[variant],"media":[{"fullUrl":image}],"isInStock":True,
                   "inventory":inventory.copy(),"price":2870,"discountedPrice":2700,"comparePrice":2700}
        doc = {"@type":"Product","name":title,"sku":sku or None,"image":[{"contentUrl":image}],
               "offers":{"@type":"Offer","url":unquote(url),"priceCurrency":"TRY","price":"2700",
                         "availability":"https://schema.org/InStock",
                         "seller":{"@type":"Organization","name":"Lezzetkapımda.com","sameAs":BASE}}}
        return ident, product, doc, slug

    def page(self, product, doc, slug):
        from tooling.pretio_crawler.adapters.tr_lezzetkapimda import APP_ID
        warm = {"appsWarmupData":{APP_ID:{"productPage_TRY_"+slug:{"catalog":{"product":product}}}}}
        return ('<script type="application/json" id="wix-warmup-data">'+json.dumps(warm)+'</script>'
                '<script type="application/ld+json">'+json.dumps(doc)+'</script>')

    def test_reviewed_city_exact_price_variant_and_image(self):
        from tooling.pretio_crawler.adapters.tr_lezzetkapimda import TrLezzetkapimdaAdapter, LOCATION
        ident,p,d,slug = self.fixture()
        adapter = TrLezzetkapimdaAdapter()
        observed = "2026-12-26T15:00:00Z"
        row = adapter.parse(self.page(p,d,slug),ident,observed)
        variant = p["productItems"][0]
        empty_plans = dict(p, productItems=[dict(variant, subscriptionPlans={})])
        self.assertEqual(adapter.parse(self.page(empty_plans,d,slug),ident,observed), row)
        for plans in (None, {"list":[{"id":"subscription"}]}, {"list":[], "unknown":True}):
            with self.subTest(plans=plans), self.assertRaises(ValueError):
                adapter.parse(self.page(dict(p,productItems=[dict(variant,subscriptionPlans=plans)]),d,slug),ident,observed)
        with self.assertRaises(ValueError):
            adapter.parse(self.page(dict(empty_plans,subscriptionPlans={"list":[{"id":"subscription"}],"oneTimePurchase":None}),d,slug),ident,observed)
        self.assertEqual((row.id,row.normal_price,row.promo_price,row.currency),
                         (ident,"2870","2700","TRY"))
        self.assertEqual(row.locations,[LOCATION])
        self.assertIsNone(row.valid_until)
        for key,val in [("currency","USD"),("productItems",[]),("isInStock",False),("media",[]),
                        ("comparePrice",2699),("options",["variant"])]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                adapter.parse(self.page(dict(p,**{key:val}),d,slug),ident,observed)
        for key,val in [("price","2699"),("availability","https://schema.org/OutOfStock"),("priceCurrency","USD")]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                adapter.parse(self.page(p,dict(d,offers=dict(d["offers"],**{key:val})),slug),ident,observed)
        with self.assertRaises(ValueError):
            adapter.parse(self.page(dict(p,productItems=[dict(p["productItems"][0],hasDiscount=False)]),d,slug),ident,observed)

    def test_unknown_prior_or_transport_error_does_not_partially_replace(self):
        from tooling.pretio_crawler.adapters.tr_lezzetkapimda import TrLezzetkapimdaAdapter, LOCATION, LISTING
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        ident,p,d,slug = self.fixture()
        adapter = TrLezzetkapimdaAdapter()
        row = adapter.parse(self.page(p,d,slug),ident,"2026-12-26T15:00:00Z").to_v2_dict()
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            feed = root/"pretio/promos/highlights/global/TR.json"
            feed.parent.mkdir(parents=True)
            (root/"pretio/promos/catalog_app.json").write_text(json.dumps({"items":[
                {"id":adapter.catalog_id,"locations":[LOCATION],"url":LISTING}]}))
            feed.write_text(json.dumps({"items":[row]}))
            module = "tooling.pretio_crawler.adapters.tr_lezzetkapimda"
            with patch(module+".http_get_text",side_effect=OSError("unavailable")):
                with self.assertRaises(OSError):
                    adapter.fetch(root,date.today())
            feed.write_text(json.dumps({"items":[dict(row,id="unreviewed")]}))
            with patch(module+".http_get_text") as fetch:
                with self.assertRaises(ValueError):
                    adapter.fetch(root,date.today())
                fetch.assert_not_called()


class AkkadiRootsAdapterTest(unittest.TestCase):
    def fixture(self):
        from urllib.parse import unquote
        from tooling.pretio_crawler.adapters.in_akkadi_roots import BASE, APP_ID, REVIEWED
        ident = next(iter(REVIEWED))
        url,pid,vid,title,sku,image,_,_ = REVIEWED[ident]
        slug = unquote(url.split("/product-page/", 1)[1])
        inventory = {"status": "in_stock"}
        variant = {"id":vid,"sku":sku or None,"isVisible":True,"optionsSelections":[],
                   "availableForPreOrder":False,"subscriptionPlans":{"list":[]},
                   "automaticDiscount":None,"surcharge":0,"inventory":inventory.copy(),
                   "price":2870,"comparePrice":2700,"hasDiscount":True}
        product = {"id":pid,"name":title,"sku":sku,"urlPart":slug,"currency":"INR",
                   "isVisible":True,"productType":"physical","options":[],"customTextFields":[],
                   "fileFields":[],"subscriptionPlans":{"list":[],"oneTimePurchase":None},
                   "productItems":[variant],"media":[{"fullUrl":image}],"isInStock":True,
                   "inventory":inventory.copy(),"price":2870,"discountedPrice":2700,"comparePrice":2700}
        doc = {"@type":"Product","name":title,"sku":sku or None,"image":[{"contentUrl":image}],
               "offers":{"@type":"Offer","url":unquote(url),"priceCurrency":"INR","price":"2700",
                         "availability":"https://schema.org/InStock",
                         "seller":{"@type":"Organization","name":"Akkadi Roots","sameAs":BASE}}}
        return ident, product, doc, slug

    def page(self, product, doc, slug):
        from tooling.pretio_crawler.adapters.in_akkadi_roots import APP_ID
        warm = {"appsWarmupData":{APP_ID:{"productPage_INR_"+slug:{"catalog":{"product":product}}}}}
        return ('<script type="application/json" id="wix-warmup-data">'+json.dumps(warm)+'</script>'
                '<script type="application/ld+json">'+json.dumps(doc)+'</script>')

    def test_reviewed_city_exact_price_variant_and_image(self):
        from tooling.pretio_crawler.adapters.in_akkadi_roots import InAkkadiRootsAdapter, LOCATION
        ident,p,d,slug = self.fixture()
        adapter = InAkkadiRootsAdapter()
        observed = "2026-12-26T15:00:00Z"
        row = adapter.parse(self.page(p,d,slug),ident,observed)
        variant = p["productItems"][0]
        empty_plans = dict(p, productItems=[dict(variant, subscriptionPlans={})])
        self.assertEqual(adapter.parse(self.page(empty_plans,d,slug),ident,observed), row)
        for plans in (None, {"list":[{"id":"subscription"}]}, {"list":[], "unknown":True}):
            with self.subTest(plans=plans), self.assertRaises(ValueError):
                adapter.parse(self.page(dict(p,productItems=[dict(variant,subscriptionPlans=plans)]),d,slug),ident,observed)
        with self.assertRaises(ValueError):
            adapter.parse(self.page(dict(empty_plans,subscriptionPlans={"list":[{"id":"subscription"}],"oneTimePurchase":None}),d,slug),ident,observed)
        self.assertEqual((row.id,row.normal_price,row.promo_price,row.currency),
                         (ident,"2870","2700","INR"))
        self.assertEqual(row.locations,[LOCATION])
        self.assertIsNone(row.valid_until)
        for key,val in [("currency","USD"),("productItems",[]),("isInStock",False),("media",[]),
                        ("comparePrice",2699),("options",["variant"])]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                adapter.parse(self.page(dict(p,**{key:val}),d,slug),ident,observed)
        for key,val in [("price","2699"),("availability","https://schema.org/OutOfStock"),("priceCurrency","USD")]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                adapter.parse(self.page(p,dict(d,offers=dict(d["offers"],**{key:val})),slug),ident,observed)
        with self.assertRaises(ValueError):
            adapter.parse(self.page(dict(p,productItems=[dict(p["productItems"][0],hasDiscount=False)]),d,slug),ident,observed)

    def test_unknown_prior_or_transport_error_does_not_partially_replace(self):
        from tooling.pretio_crawler.adapters.in_akkadi_roots import InAkkadiRootsAdapter, LOCATION, LISTING
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        ident,p,d,slug = self.fixture()
        adapter = InAkkadiRootsAdapter()
        row = adapter.parse(self.page(p,d,slug),ident,"2026-12-26T15:00:00Z").to_v2_dict()
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            feed = root/"pretio/promos/highlights/global/IN.json"
            feed.parent.mkdir(parents=True)
            (root/"pretio/promos/catalog_app.json").write_text(json.dumps({"items":[
                {"id":adapter.catalog_id,"locations":[LOCATION],"url":LISTING}]}))
            feed.write_text(json.dumps({"items":[row]}))
            module = "tooling.pretio_crawler.adapters.in_akkadi_roots"
            with patch(module+".http_get_text",side_effect=OSError("unavailable")):
                with self.assertRaises(OSError):
                    adapter.fetch(root,date.today())
            feed.write_text(json.dumps({"items":[dict(row,id="unreviewed")]}))
            with patch(module+".http_get_text") as fetch:
                with self.assertRaises(ValueError):
                    adapter.fetch(root,date.today())
                fetch.assert_not_called()


class FarmacenterAdapterTest(unittest.TestCase):
    def fixture(self):
        from tooling.pretio_crawler.adapters.py_farmacenter import REVIEWED
        ident = next(iter(REVIEWED))
        sku,url,title,original,_,_,_,_ = REVIEWED[ident]
        data = {"sku":{"fen":f"1:{sku}:{sku}:U:1","com":sku},
                "producto":{"codigo":sku},"nombreCompleto":title,"nomPresentacion":"U",
                "moneda":{"cod":"PYG","sim":"PYG"},"precioMonto":28369,
                "variante":{"codigo":sku,"codigoCompleto":sku+sku,"nombre":"única",
                            "nombreCompleto":title,"url":url,"ordenVariante":"1",
                            "img":{"u":original},"tieneStock":True}}
        return ident, data

    def page(self, data):
        sku = data["producto"]["codigo"]
        return ('<div class="preciosWrapper" data-fn="fnRedondearDescuentos"><div class="precios">'
                '<del class="precio lista"><span class="sim">PYG</span> <span class="monto">28.369</span></del>'
                '<strong class="precio venta"><span class="sim">PYG</span> <span class="monto">14.185</span></strong></div></div>'
                '<div id="_jsonDataFicha_">'+json.dumps(data)+'</div>'
                '<form id="frmComprarArticulo" class="frmComprar">'
                f'<input name="sku" value="1:{sku}:{sku}:U:1"><input name="qty" type="text" value="1">'
                '<button id="btnComprar" type="submit" class="btn btn01" >Agregar</button></form>'
                '<div class="precios"><del class="precio lista"><span class="sim">PYG</span><span class="monto">9.999</span></del>'
                '<strong class="precio venta"><span class="sim">PYG</span><span class="monto">1.000</span></strong></div>')

    def test_exact_reviewed_sale_ignores_related_item(self):
        from tooling.pretio_crawler.adapters.py_farmacenter import PyFarmacenterAdapter, REVIEWED
        ident,data = self.fixture()
        adapter = PyFarmacenterAdapter()
        observed = "2026-12-26T16:00:00Z"
        row = adapter.parse(self.page(data),ident,observed)
        self.assertEqual((row.id,row.normal_price,row.promo_price,row.currency),
                         (ident,"28369","14185","PYG"))
        self.assertEqual(row.locations,REVIEWED[ident][-1])
        self.assertIsNone(row.valid_until)
        for key,val in [("precioMonto",28370),("moneda",{"cod":"USD"}),("nomPresentacion","pack")]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                adapter.parse(self.page(dict(data,**{key:val})),ident,observed)
        for key,val in [("img",{"u":"//example.test/other.jpg"}),("codigo","wrong"),("tieneStock",None)]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                adapter.parse(self.page(dict(data,variante=dict(data["variante"],**{key:val}))),ident,observed)
        self.assertIsNone(adapter.parse(self.page(dict(data,variante=dict(data["variante"],tieneStock=False))),ident,observed))
        with self.assertRaises(ValueError):
            adapter.parse(self.page(data).replace('value="1">','value="2">'),ident,observed)

    def test_unreviewed_prior_and_transport_error_preserve_existing(self):
        from tooling.pretio_crawler.adapters.py_farmacenter import PyFarmacenterAdapter, LOCATIONS, LISTING
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        adapter=PyFarmacenterAdapter()
        ident,data=self.fixture()
        row=adapter.parse(self.page(data),ident,"2026-12-26T16:00:00Z").to_v2_dict()
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            feed=root/"pretio/promos/highlights/global/PY.json"
            feed.parent.mkdir(parents=True)
            (root/"pretio/promos/catalog_app.json").write_text(json.dumps({"items":[
                {"id":adapter.catalog_id,"locations":LOCATIONS,"url":LISTING}]}))
            feed.write_text(json.dumps({"items":[row]}))
            module="tooling.pretio_crawler.adapters.py_farmacenter"
            with patch(module+".http_get_text",side_effect=OSError("unavailable")):
                with self.assertRaises(OSError):
                    adapter.fetch(root,date.today())
            feed.write_text(json.dumps({"items":[dict(row,id="unreviewed")]}))
            with patch(module+".http_get_text") as fetch:
                with self.assertRaises(ValueError):
                    adapter.fetch(root,date.today())
                fetch.assert_not_called()


class IloiloAdapterTest(unittest.TestCase):
    def test_grouped_price_and_single_stock_quantity(self):
        from tooling.pretio_crawler.adapters.ph_iloilo import PhIloiloAdapter, REVIEWED, BASE

        a = PhIloiloAdapter()
        for ident, visible, stock, quantity in (
            ("obs24-iloilo-ph-339989", "3,395.00", "1", '<input type="hidden" name="quantity" value="1">'),
            ("obs24-iloilo-ph-331610", "1,760.00", "2", '<input min="1" max="2" name="quantity" value="1">'),
        ):
            sku, pid, title, url, image, _, normal, promo = REVIEWED[ident]
            doc = {"@type": "Product", "sku": sku, "name": title, "url": url, "image": image,
                   "offers": [{"@type": "Offer", "url": url, "priceCurrency": "PHP", "price": promo,
                               "availability": "http://schema.org/InStock",
                               "seller": {"url": BASE, "name": "Iloilo Supermart Online- Aton Guid ini!"},
                               "priceSpecification": {"price": promo, "priceCurrency": "PHP"}}]}
            page = (f'<h1 class="product_title entry-title">{title}</h1>'
                    '<script type="application/ld+json">'+json.dumps(doc)+'</script>'
                    f'<p class="stock in-stock">{stock} in stock</p>'
                    '<p class="price"><span class="woocommerce-Price-amount amount"><bdi>'
                    '<span class="woocommerce-Price-currencySymbol">&#8369;</span>'+visible+'</bdi></span></p>'
                    f'<form class="cart" action="{url}" method="post">'+quantity+
                    f'<button name="add-to-cart" value="{pid}">Add to cart</button></form>')
            observed = "2027-01-01T20:29:00Z"
            self.assertEqual(a.parse(page, ident, observed).promo_price, promo)
            for bad in (page.replace(visible, "3,39,5.00"),
                        page.replace('name="quantity" value="1"', 'name="quantity" value="2"')):
                with self.assertRaises(ValueError):
                    a.parse(bad, ident, observed)
            if stock == "1":
                with self.assertRaises(ValueError):
                    a.parse(page.replace("1 in stock", "2 in stock"), ident, observed)

    def test_missing_reviewed_offer_requires_confirmed_listing_absence(self):
        from unittest.mock import patch
        from urllib.error import HTTPError
        from tooling.pretio_crawler.adapters.ph_iloilo import PhIloiloAdapter, REVIEWED
        adapter = PhIloiloAdapter()
        ident, other = list(REVIEWED)[:2]
        url, other_url = REVIEWED[ident][3], REVIEWED[other][3]
        for code in (404, 410, 403, 429, 500):
            with patch("tooling.pretio_crawler.adapters.ph_iloilo.http_get_text",
                       side_effect=HTTPError(url, code, "test", {}, None)):
                if code in (404, 410):
                    self.assertIsNone(adapter._reviewed_offer(ident, "2026-12-31T08:00:00Z", other_url))
                else:
                    with self.assertRaises(HTTPError):
                        adapter._reviewed_offer(ident, "2026-12-31T08:00:00Z", other_url)
                for listing in ("", url + other_url):
                    with self.assertRaises(HTTPError):
                        adapter._reviewed_offer(ident, "2026-12-31T08:00:00Z", listing)

    def test_reviewed_discount_stock_and_scope(self):
        from tooling.pretio_crawler.adapters.ph_iloilo import PhIloiloAdapter, REVIEWED, LOCATION, BASE
        adapter=PhIloiloAdapter()
        ident=next(iter(REVIEWED))
        sku,pid,title,url,image,_,normal,promo=REVIEWED[ident]
        doc={"@type":"Product","sku":sku,"name":title,"url":url,"image":image,
             "offers":[{"@type":"Offer","url":url,"priceCurrency":"PHP","price":promo,
                        "availability":"http://schema.org/InStock",
                        "seller":{"url":BASE,"name":"Iloilo Supermart Online- Aton Guid ini!"},
                        "priceSpecification":{"price":promo,"priceCurrency":"PHP"}}]}
        page=(f'<h1 class="product_title entry-title">{title}</h1>'
              '<script type="application/ld+json">'+json.dumps(doc)+'</script>'
              '<p class="stock in-stock">5 in stock</p>'
              '<p class="price"><span class="woocommerce-Price-amount amount"><bdi>'
              '<span class="woocommerce-Price-currencySymbol">&#8369;</span>'+promo+'</bdi></span></p>'
              f'<form class="cart" action="{url}" method="post"><input min="1" max="5" name="quantity" value="1">'
              f'<button name="add-to-cart" value="{pid}">Add to cart</button></form>')
        observed="2026-12-26T16:30:00Z"
        row=adapter.parse(page,ident,observed)
        self.assertEqual((row.id,row.normal_price,row.promo_price,row.currency),(ident,"180.00","65.00","PHP"))
        self.assertEqual(row.locations,[LOCATION])
        self.assertIsNone(row.valid_until)
        for old,new in [("Save 115","Save 110"),("65.00","66.00"),("PHP","USD"),
                        ("388086","999999"),('min="1"','min="2"'),("5 in stock","0 in stock"),
                        ("Artboard-1Squares-2-1.jpg","other.jpg")]:
            with self.subTest(old=old),self.assertRaises(ValueError):
                adapter.parse(page.replace(old,new),ident,observed)


class MetroAdapterTest(unittest.TestCase):
    def fixture(self):
        from tooling.pretio_crawler.adapters.pe_metro import REVIEWED
        ident=next(iter(REVIEWED))
        url,pid,ean,title,image,name=REVIEWED[ident]
        sku,slug=ident.split("-")[-1],url.split("/")[-2]
        key="Product:"+slug
        n,q=21.9,16.9
        offer={"ListPrice":n,"Price":q,"PriceWithoutDiscount":q,"AvailableQuantity":100,"IsAvailable":True,
               **{k:[] for k in ("Teasers","PromotionTeasers","BuyTogether","DiscountHighLight","GiftSkuIds")}}
        seller={"sellerId":"1","sellerName":"CENCOSUD RETAIL PERU S.A.","sellerDefault":True}
        data=[{"productId":pid,"productName":title,"link":url,"items":[{"itemId":sku,"name":title,"ean":ean,
                "measurementUnit":"un","unitMultiplier":1,"images":[{"imageUrl":image.replace("metroio.vtexassets.com","metroio.vteximg.com.br")}],
                "sellers":[dict(seller,commertialOffer=offer,addToCartLink="https://www.metro.pe/checkout/cart/add?sku="+sku+"&qty=1&seller=1&price=1690")]}]}]
        state={key:{"productId":pid,"productName":title,"linkText":slug,"items":[{"id":"sku"}]},
               "sku":{"itemId":sku,"ean":ean,"measurementUnit":"un","unitMultiplier":1,"sellers":[{"id":"seller"}],"images":[{"id":"image"}]},
               "seller":dict(seller,commertialOffer={"id":"offer"}),
               "offer":{"AvailableQuantity":100,"teasers":[],"discountHighlights":[],"ListPrice":n,"Price":q,"spotPrice":q},
               "$"+key+".priceRange.listPrice":{"lowPrice":n,"highPrice":n},
               "$"+key+".priceRange.sellingPrice":{"lowPrice":q,"highPrice":q},"image":{"imageUrl":image}}
        return ident,data,state,{"culture":{"currency":"PEN","country":"PER"}}

    def page(self,state,runtime):
        return '<template data-type="json" data-varname="__STATE__"><script>'+json.dumps(state)+'</script></template>'+(
            '<template data-type="json" data-varname="__RUNTIME__"><script>'+json.dumps(runtime)+'</script></template>')

    def test_metro_exact_price_and_currency(self):
        from tooling.pretio_crawler.adapters.pe_metro import PeMetroAdapter,LOCATION
        ident,data,state,runtime=self.fixture()
        a=PeMetroAdapter()
        row=a.parse(data,self.page(state,runtime),ident,"2026-12-26T20:00:00Z")
        self.assertEqual((row.id,row.normal_price,row.promo_price,row.currency,row.locations),(ident,"21.90","16.90","PEN",[LOCATION]))
        self.assertIsNone(row.valid_until)
        from copy import deepcopy
        for key,val in [("ListPrice",22),("AvailableQuantity",0),("Teasers",[{}]),("PriceWithoutDiscount",20)]:
            bad=deepcopy(data)
            bad[0]["items"][0]["sellers"][0]["commertialOffer"][key]=val
            with self.subTest(key=key), self.assertRaises(ValueError):
                a.parse(bad,self.page(state,runtime),ident,row.observed_at)
        with self.assertRaises(ValueError):
            a.parse(data,self.page(state,{"culture":{"currency":"USD","country":"PER"}}),ident,row.observed_at)
        for key,val in [("offer",dict(state["offer"],Price=16)),("image",{"imageUrl":"https://invalid.example/x.jpg"})]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                a.parse(data,self.page(dict(state,**{key:val}),runtime),ident,row.observed_at)



class MytiendaAdapterTest(unittest.TestCase):
    def test_complete_search_allows_authoritative_absence_only(self):
        from tooling.pretio_crawler.adapters.co_mytienda import _complete_search
        card = '<div class="card h-100 product-container border-white product-card-modern" id="pruu354">'
        data = dict(html=card, totalResultados=1, cantidadPagina=1, cantidadAcumulada=1, hayMas=False)
        self.assertEqual(_complete_search(data), (card, {"354"}))
        self.assertNotIn("92", _complete_search(data)[1])
        for bad in [dict(data, hayMas=True), dict(data, totalResultados=2),
                    dict(data, cantidadPagina=True), dict(data, html=card+card),
                    dict(data, html=card.replace("product-card-modern", "changed"))]:
            with self.assertRaises(ValueError):
                _complete_search(bad)

    def test_exact_branch_promo_card(self):
        from tooling.pretio_crawler.adapters.co_mytienda import CoMytiendaAdapter, REVIEWED, LOCATION, _scope
        a = CoMytiendaAdapter()
        ident = next(iter(REVIEWED))
        title, image, _, _ = REVIEWED[ident]
        sku = ident.rsplit("-", 1)[-1]
        scope = '<option selected style="color:black;" data-sede="MyTienda Aranjuez" data-idsede="7" value="7">'
        scope += '<script>soloPromocionInicial: true,</script>'
        _scope(scope)
        for bad in [scope.replace('Aranjuez', 'Santa Fe'), scope.replace('value="7"', 'value="5"'),
                    scope.replace('true', 'false')]:
            with self.assertRaises(ValueError):
                _scope(bad)
        obj = json.dumps(dict(IdProducto=int(sku), Presentacion="UND", Precio=6640, CantUnidad=0))
        card = (f'<div class="card h-100 product-container border-white product-card-modern" id="pruu{sku}" '
                'data-presentacion="UND" data-perfil-tarjeta="MyTienda" data-agotado="">'
                '<span class="badge position-absolute text-white bg-warning product-discount-modern">Promoci&#xF3;n</span>'
                '<span class="badge position-absolute bg-danger text-white fw-bold">-20%</span>'
                f'<img class="mt-2 card-img-top h-50" src="{image}">'
                f'<p class="mb-1 fw-bolder producto-tarjeta-titulo">{title}</p>'
                '<small class="text-muted">Antes:</small><span class="text-decoration-line-through text-muted">$8,300 UND</span>'
                '<span class="text-danger fw-bold">$6,640 UND</span>'
                f"<input type=\"number\" min=\"1\" value=\"1\" required data-oproducto='{obj}'>"
                f'<button type="button" class="btn btn-danger mt-1 m-2  agregarcarrito" data-IdProducto="{sku}">Agregar</button>'
                '</div>')
        observed = "2026-12-26T21:30:00Z"
        row = a.parse(card, ident, observed)
        self.assertEqual((row.normal_price, row.promo_price, row.currency, row.locations),
                         ("8300", "6640", "COP", [LOCATION]))
        self.assertIsNone(row.valid_until)
        for bad in [card+card, card.replace('data-agotado=""', 'data-agotado="true"'),
                    card.replace('Antes:', 'MSRP:'), card.replace('6,640', '6,641'),
                    card.replace('-20%', '-30%'), card.replace('7703022015504', '9999999999999'),
                    card.replace('data-IdProducto="'+sku, 'data-IdProducto="999'),
                    card.replace('value="1"', 'value="2"'), card.replace(title, 'wrong')]:
            with self.assertRaises(ValueError):
                a.parse(bad, ident, observed)



class ExclusivelyFoodAdapterTest(unittest.TestCase):
    def test_exact_product_price_and_campaign(self):
        from datetime import date
        from copy import deepcopy
        from tooling.pretio_crawler.adapters.za_exclusively_food import ZaExclusivelyFoodAdapter, REVIEWED, LOCATIONS
        a = ZaExclusivelyFoodAdapter()
        ident = next(iter(REVIEWED))
        url, sku, title, image, _ = REVIEWED[ident]
        offer = {"@type":"Offer", "url":url, "priceCurrency":"ZAR",
                 "seller":{"@type":"Organization", "name":"Exclusively Food", "url":"https://exclusivelyfood.co.za"},
                 "availability":"https://schema.org/InStock", "price":"15.99",
                 "priceSpecification":[{"@type":"UnitPriceSpecification", "price":"15.99","priceCurrency":"ZAR","validThrough":"2027-01-03"},
                                       {"@type":"UnitPriceSpecification", "price":"17.50","priceCurrency":"ZAR","priceType":"https://schema.org/ListPrice"}],
                 "validFrom":"2026-12-21T00:00:00+02:00", "validThrough":"2027-01-03T23:59:59+02:00", "priceValidUntil":"2027-01-03"}
        product = {"@type":"Product","@id":url+"#product","url":url,"sku":sku,"name":title,"image":image,"offers":[offer]}
        def page(product):
            return '<script type="application/ld+json">'+json.dumps({"@graph":[product]})+'</script>' + ''.join(
                '<meta property="'+key+'" content="'+value+'">' for key,value in
                [("og:price:standard_amount","17.50"),("product:price:amount","15.99"),("product:sale_price:amount","15.99"),
                 ("product:price:currency","ZAR"),("product:sale_price:currency","ZAR")])
        observed="2026-12-26T23:30:00Z"
        row=a.parse(page(product),ident,date(2026,12,27),observed)
        self.assertEqual((row.normal_price,row.promo_price,row.currency,row.locations,row.valid_until),("17.50","15.99","ZAR",LOCATIONS,"2027-01-03"))
        self.assertIsNone(a.parse(page(product),ident,date(2027,1,4),observed))
        for key,value in [("sku","wrong"),("image","https://example.com/x.jpg")]:
            with self.assertRaises(ValueError):
                a.parse(page(dict(product,**{key:value})),ident,date(2026,12,27),observed)
        for key,value in [("price","15.00"),("priceCurrency","USD"),("validThrough","2027-01-04T23:59:59+02:00")]:
            bad=deepcopy(product)
            bad["offers"][0][key]=value
            with self.assertRaises(ValueError):
                a.parse(page(bad),ident,date(2026,12,27),observed)



class EcTiaAdapterTest(unittest.TestCase):
    def test_reviewed_product_price_and_dates(self):
        import json
        from datetime import date
        from tooling.pretio_crawler.adapters.ec_tia import EcTiaAdapter, REVIEWED
        sku = "155084000"
        url, title, pid, image, *_ = REVIEWED[sku]
        adapter = EcTiaAdapter()
        product = {"@type": "Product", "sku": sku, "url": url, "name": title,
                   "image": image.split("?")[0],
                   "offers": {"@type": "Offer", "url": url, "priceCurrency": "USD",
                              "price": "339.00", "priceValidUntil": "2030-01-01",
                              "seller": {"name": "TIA"}, "availability": "https://schema.org/InStock",
                              "itemCondition": "https://schema.org/NewCondition"}}
        def html(p, promo="339,00", amount="339.00"):
            return ('<script type="application/ld+json">' + json.dumps({"@graph": [p]}) + '</script>'
                    + f'<form data-product-sku="{sku}"></form><div data-role="priceBox" data-product-id="{pid}">'
                    + f'<span class="price-label">Precio habitual</span><span id="old-price-{pid}" data-price-amount="399.004001" data-price-type="oldPrice"><span class="price">$399,00</span></span>'
                    + f'<span class="price-label">Precio Especial</span><span id="product-price-{pid}" data-price-amount="{amount}" data-price-type="finalPrice"><span class="price">${promo}</span></span>')
        observed = "2026-12-29T02:00:00Z"
        today = date(2026, 12, 29)
        original = adapter.parse(html(product), sku, today, observed)
        self.assertEqual(original.id, "tia-ec-oferwow-" + sku)
        self.assertEqual(original.valid_until, "2027-01-10")
        self.assertEqual(original.promo_price, "339.00")
        product["offers"]["price"] = "329.00"
        updated = adapter.parse(html(product, "329,00", "329.003501"), sku, today, observed)
        self.assertEqual(updated.id, "obs24-tia-ec-" + sku)
        self.assertIsNone(updated.valid_until)
        self.assertEqual(updated.promo_price, "329.00")
        with self.assertRaises(ValueError):
            adapter.parse(html(product, "329,00", "330.00"), sku, today, observed)
        product["offers"]["availability"] = "https://schema.org/OutOfStock"
        with self.assertRaises(ValueError):
            adapter.parse(html(product, "329,00", "329.00"), sku, today, observed)
        product["offers"]["availability"] = "https://schema.org/InStock"
        product["sku"] = "other"
        with self.assertRaises(ValueError):
            adapter.parse(html(product, "329,00", "329.00"), sku, today, observed)

if __name__ == "__main__":
    unittest.main()


class SouthstarAdapterTest(unittest.TestCase):
    def test_reviewed_single_variant_and_fail_closed(self):
        import copy
        import json
        from tooling.pretio_crawler.adapters.ph_southstar import PhSouthstarAdapter, REVIEWED, BASE, LOCATION
        adapter = PhSouthstarAdapter()
        sku = "96064"
        pid, vid, slug, title, ver = REVIEWED[sku]
        image = BASE + "/cdn/shop/files/" + sku + ".jpg?v=" + ver
        cdn = "https://cdn.shopify.com/s/files/1/0257/1884/9583/files/" + sku + ".jpg?v=" + ver
        variant = {"id": vid, "product_id": pid, "title": "Default Title", "sku": sku,
                   "available": True, "price": "116.00", "compare_at_price": "145.00", "requires_shipping": True}
        collection = {"products": [{"id": pid, "handle": slug, "title": title, "variants": [variant],
                                    "images": [{"src": cdn, "product_id": pid}]}]}
        detail = {"id": pid, "title": title, "handle": slug, "available": True,
                  "price": 11600, "compare_at_price": 14500, "price_varies": False, "compare_at_price_varies": False,
                  "requires_selling_plan": False, "selling_plan_groups": [],
                  "featured_image": image.removeprefix("https:"), "images": [image.removeprefix("https:")],
                  "variants": [{"id": vid, "sku": sku, "title": "Default Title", "available": True,
                                "requires_shipping": True, "price": 11600, "compare_at_price": 14500,
                                "requires_selling_plan": False, "selling_plan_allocations": [],
                                "quantity_rule": {"min": 1, "max": None, "increment": 1}}]}
        def page(d, regular="145.00"):
            return ('<meta property="og:price:amount" content="116.00">'
                    '<meta property="og:price:currency" content="PHP">'
                    f'<meta property="og:image:secure_url" content="{image}">'
                    f'<product-info data-url="/products/{slug}"><small class="price-item price-item--regular">₱{regular}</small></product-info>'
                    '<script>product = ' + json.dumps(d, separators=(",", ":")) + ';</script>')
        observed = "2026-12-27T05:57:23Z"
        offer = adapter.parse(collection, page(detail), sku, observed)
        self.assertEqual((offer.normal_price, offer.promo_price, offer.locations, offer.image_url),
                         ("145.00", "116.00", [LOCATION], image))
        with self.assertRaises(ValueError):
            adapter.parse(collection, page(detail, "150.00"), sku, observed)
        with self.assertRaises(ValueError):
            adapter.parse({"products": []}, page(detail), sku, observed)
        wrong = copy.deepcopy(detail)
        wrong["variants"][0]["requires_selling_plan"] = True
        with self.assertRaises(ValueError):
            adapter.parse(collection, page(wrong), sku, observed)
        wrong = copy.deepcopy(collection)
        wrong["products"][0]["variants"][0]["price"] = "115.00"
        with self.assertRaises(ValueError):
            adapter.parse(wrong, page(detail), sku, observed)
        wrong = copy.deepcopy(collection)
        wrong["products"][0]["images"][0]["src"] = "https://untrusted.example/image.jpg"
        with self.assertRaises(ValueError):
            adapter.parse(wrong, page(detail), sku, observed)
        unavailable = copy.deepcopy(collection)
        unavailable["products"][0]["variants"][0]["available"] = False
        with self.assertRaises(ValueError):
            adapter.parse(unavailable, page(detail), sku, observed)
        out = copy.deepcopy(detail)
        out["available"] = out["variants"][0]["available"] = False
        self.assertIsNone(adapter.parse(unavailable, page(out), sku, observed))


class MyExHealthAdapterTest(unittest.TestCase):
    def test_reviewed_offer_and_fail_closed(self):
        from tooling.pretio_crawler.adapters.my_exhealth import MyExHealthAdapter, REVIEWED, BASE, LOCATION
        adapter = MyExHealthAdapter()
        for sku, (slug, img, title, _, size) in REVIEWED.items():
            with self.subTest(sku=sku):
                url = BASE + 'product/' + slug + '/'
                image = BASE + 'wp-content/uploads/2024/04/' + img
                def prices(old='51.20', new='47.40'):
                    return (f'<del aria-hidden="true"><span>&#82;&#77;</span>{old}</del>'
                            f'<ins aria-hidden="true"><span>&#82;&#77;</span>{new}</ins>')
                home = ('<h2>Special Promotion Products</h2><ul class="products columns-4">'
                        f'<li class="sale instock purchasable product-type-simple"><a href="{url}">'
                        f'<img srcset="{image} 1000w"></a><h2 class="woocommerce-loop-product__title">{title}</h2>'
                        + prices() + '</li></ul>')
                product = {'@type':'Product','sku':sku,'name':title,'url':url,'image':image,
                           'offers':[{'@type':'Offer','url':url,'priceCurrency':'MYR','price':'47.40',
                                      'priceSpecification':{'priceCurrency':'MYR','price':'47.40'},
                                      'availability':'http://schema.org/InStock','seller':{'url':BASE.rstrip('/')},
                                      'priceValidUntil':'2027-12-31'}]}
                detail = ('<script type="application/ld+json">' + json.dumps(product) + '</script>'
                          f'<img class="wp-post-image" data-src="{image}"><p class="price">' + prices() + '</p>')
                obs = '2026-12-27T14:35:00Z'
                offer = adapter.parse(home, detail, sku, obs)
                self.assertEqual((offer.id,offer.normal_price,offer.promo_price,offer.currency,offer.locations,offer.package_size,offer.valid_until),
                                 ('obs24-exhealth-my-'+sku.lower(),'51.20','47.40','MYR',[LOCATION],size,None))
                for a,b in [(home.replace('Special Promotion Products','All Products'),detail),
                            (home.replace('instock','outofstock'),detail),
                            (home.replace('51.20','50.20'),detail),
                            (home,detail.replace('InStock','OutOfStock')),
                            (home,detail.replace('47.40','46.40')),
                            (home,detail.replace('wp-post-image','unrelated')),
                            (home,detail.replace('MYR','USD'))]:
                    with self.assertRaises(ValueError):
                        adapter.parse(a,b,sku,obs)
                self.assertIsNone(adapter.parse(home.replace('51.20','48.00'),detail.replace('51.20','48.00'),sku,obs))


class RoZedAdapterTest(unittest.TestCase):
    def test_reviewed_single_item_discount_fail_closed(self):
        import json
        from tooling.pretio_crawler.adapters.ro_zed import RoZedAdapter, REVIEWED, BASE, LOCATION
        adapter = RoZedAdapter()
        self.assertEqual(adapter.max_items, 5)
        self.assertEqual(REVIEWED["ZP-YW6NNCG1PV"][3], "40 pcs")
        self.assertEqual(REVIEWED["ZP-JQTCTC3TZZ"][3], "375 g / 30 pcs")
        for sku, (slug, title, brand, size, barcode, image_id) in REVIEWED.items():
            path = "/products/" + slug
            url = BASE + path
            image = f"{BASE}/img/{image_id[:2]}/{image_id}-800.webp"
            obs = "2026-12-27T20:03:08Z"
            card = (f'<a class="line-clamp-2 min-h-12" href="{path}">{title}</a></div>'
                    '<div class="mt-4 flex flex-col"><span class="text-ink type-price">64,99 lei</span>'
                    '<s class="text-muted">87,99 lei</s>Cel mai mic preț din ultimele 30 de zile</div>'
                    '<div class="relative mt-auto flex-none">')
            product = {"@type":"Product","sku":sku,"name":title,"@id":url+"#product",
                       "brand":{"@type":"Brand","name":brand},"image":[image],
                       "offers":{"url":url,"availability":"https://schema.org/InStock","priceCurrency":"RON",
                                 "price":"64.99","priceValidUntil":"2027-01-26",
                                 "shippingDetails":{"shippingDestination":{"addressCountry":"RO"}}}}
            if barcode:
                product["gtin13"] = barcode
            def page(p):
                return ('<script type="application/ld+json">'+json.dumps(p)+'</script>'
                        f'<h1>{title}</h1>64,99 lei 87,99 lei Prețul anterior, 87,99 lei, este cel mai mic preț din ultimele 30 de zile. În stoc Adaugă în coș')
            row = adapter.parse(card, page(product), sku, obs)
            self.assertEqual((row.normal_price,row.promo_price,row.image_url,row.locations,row.valid_until),
                             ("87.99","64.99",image,[LOCATION],None))
            for a,b in [(card.replace("87,99","88,99"),page(product)),
                        (card.replace("Cel mai mic","Alt"),page(product)),
                        (card,page(product).replace("InStock","OutOfStock")),
                        (card,page(product).replace("RON","USD")),
                        (card, page(product).replace(image,"https://untrusted.example/a.webp")),
                        (card+card,page(product)),
                        (card,page(product).replace("64.99","67.99")),
                        (card,page(product).replace("În stoc","Stoc epuizat"))]:
                with self.assertRaises(ValueError):
                    adapter.parse(a,b,sku,obs)


class NaBearesAdapterTest(unittest.TestCase):
    def test_cash_price_stock_and_exact_product(self):
        from html import escape
        from tooling.pretio_crawler.adapters.na_beares import NaBearesAdapter, REVIEWED, LOCATION
        a = NaBearesAdapter()
        for sku, (pid, url, title, name, image) in REVIEWED.items():
            with self.subTest(sku=sku):
                price = (f'<span id="product-price-{pid}" data-price-amount="99.99" data-price-type="finalPrice">'
                         '<span class="price">N$ 99.99</span></span>'
                         '<span class="original-price"><span class="price-label">Was</span>'
                         '<span class="price">N$ 129.99</span></span>')
                listing = (f'<div id="product-item-info_{pid}"><img class="product-image-photo" '
                           f'src="{escape(image)}"><a class="product-item-link" href="{url}">{title}</a>'
                           + price + price + '</div>')
                detail = (price + '<meta itemprop="price" content="99.99" />'
                          '<meta itemprop="priceCurrency" content="NAD" />'
                          '<div class="stock available" title="Availability"><span>In stock</span></div>'
                          f'<div class="value" itemprop="sku">{sku}</div>'
                          f'<h1 class="page-title"><span itemprop="name">{title}</span></h1>'
                          '<div class="instore-stock-status-wrapper unavailable pending">')
                obs = "2026-12-27T21:27:00Z"
                offer = a.parse(listing, detail, sku, obs)
                self.assertEqual((offer.product_name, offer.normal_price, offer.promo_price, offer.currency,
                                  offer.locations, offer.image_url, offer.valid_until),
                                 (name, "129.99", "99.99", "NAD", [LOCATION], image, None))
                for l,d in [(listing+listing,detail),
                            (listing.replace('129.99','130.99'),detail),
                            (listing.replace(escape(image),'https://example.test/a.jpg'),detail),
                            (listing,detail.replace('In stock','Out of stock')),
                            (listing,detail.replace('NAD','USD')),
                            (listing,detail.replace(sku,'999999')),
                            (listing,detail.replace('99.99','100.99'))]:
                    with self.assertRaises(ValueError):
                        a.parse(l,d,sku,obs)
                self.assertIsNone(a.parse(listing.replace('129.99','100.00'),detail.replace('129.99','100.00'),sku,obs))
                # Product gone from a recognisable listing (other card present): ended, not an error.
                other = '<div id="product-item-info_99999"></div>'
                self.assertIsNone(a.parse(other, detail, sku, obs))
                self.assertFalse(a.on_listing(other, sku))
                # No product cards at all, or a paginated listing: stay an error.
                for bad in ('<div class="empty"></div>', listing + '<li class="item pages-item-next">'):
                    with self.assertRaises(ValueError):
                        a.parse(bad, detail, sku, obs)

                # A cluster may be in stock while its specific branch has zero.
                from tooling.pretio_crawler.adapters.na_beares import STOCK_API, REGIONAL_SKUS, CITY_LOCATIONS
                config = {"Vaimo_LewisGroupStockProvider/js/store-switcher":
                          {"stockApiUrl": STOCK_API + ":sku", "productSku": sku}}
                detail += '<div class="store-switcher" data-mage-init=' + "'" + escape(json.dumps(config)) + "'>"
                def branch(city, quantity):
                    return {"country":"NA","city":city,"name":"Beares "+city,"is_in_stock":True,
                            "location_quantities":[{"name":"Beares "+city,"quantity":quantity}]}
                data = [branch("Ondangwa", 2), branch("Oshakati", 0)]
                stock = a.verify_stock(offer, sku, detail, data)
                self.assertEqual(stock.locations, [CITY_LOCATIONS["Ondangwa"]] if sku in REGIONAL_SKUS else [LOCATION])
                self.assertIsNone(a.verify_stock(offer, sku, detail, [branch("Oshakati", 0)]))
                with self.assertRaises(ValueError):
                    a.verify_stock(offer, sku, detail, [])
                with self.assertRaises(ValueError):
                    a.verify_stock(offer, sku, detail.replace(STOCK_API,"https://example.test/"), data)


class ClSantaIsabelAdapterTest(unittest.TestCase):
    def test_verified_price_stock_and_identity(self):
        from tooling.pretio_crawler.adapters.cl_santaisabel import ClSantaIsabelAdapter, REVIEWED
        a = ClSantaIsabelAdapter()
        loc = [{"type":"country","country":"Chile","country_code":"CL"}]
        for key,(url,sku,gtin,title,brand,size,image) in REVIEWED.items():
            p = {"@type":"Product","@id":url,"url":url,"sku":sku,"gtin":gtin,"name":title,
                 "brand":{"name":brand},"image":[image+"?v=123"],
                 "offers":{"@type":"Offer","url":url,"priceCurrency":"CLP","price":2990,
                           "itemCondition":"https://schema.org/NewCondition","availability":"https://schema.org/InStock",
                           "priceSpecification":[{"priceType":"https://schema.org/StrikethroughPrice","priceCurrency":"CLP","price":3590}]}}
            def page(product):
                return ('<script type="application/ld+json">'+json.dumps([product])+'</script>'
                        '<div class="flex items-baseline text-neutral700 gap-2 md:gap-3 font-bold text-2xl lg:text-3xl mt-0">$<!-- -->2.990<span class="text-lg line-through text-grey-dark font-semibold text-2xl">$<!-- -->3.590</span></div>')
            row = a.parse(page(p),key,loc,"2026-12-29T05:30:00Z")
            self.assertEqual((row.id,row.normal_price,row.promo_price,row.valid_until,row.locations),
                             ("obs24-santaisabel-cl-"+key,"3590","2990",None,loc))
            for bad in [page(p).replace("3.590","3.690"),page(p).replace(sku,"invalid-sku"),
                        page(p).replace(image,"https://example.org/untrusted.jpg"),
                        page(p).replace('"priceCurrency": "CLP"','"priceCurrency": "USD"')]:
                with self.assertRaises(ValueError):
                    a.parse(bad,key,loc,"2026-12-29T05:30:00Z")
            self.assertIsNone(a.parse(page(p).replace("InStock","OutOfStock"),key,loc,"2026-12-29T05:30:00Z"))


class PfTahitiPasCherAdapterTest(unittest.TestCase):
    def test_price_date_and_identity(self):
        from datetime import date
        from tooling.pretio_crawler.adapters.pf_tahiti_pas_cher import PfTahitiPasCherAdapter, REVIEWED, BASE, LOCATION
        a = PfTahitiPasCherAdapter()
        sku = "099096"
        row_id, url = REVIEWED[sku]
        p = {"@type":"Product","@id":url+"#product","url":url,"sku":sku,"name":"BOWLING BOIS",
             "image":BASE+"/wp-content/uploads/099096.jpg",
             "offers":[{"@type":"Offer","url":url,"priceCurrency":"XPF","price":"2490",
                        "availability":"https://schema.org/InStock","priceValidUntil":"2026-12-31",
                        "seller":{"name":"TAHITI PAS CHER","url":BASE},
                        "priceSpecification":[
                            {"@type":"UnitPriceSpecification","price":"2490","priceCurrency":"XPF","validThrough":"2026-12-31"},
                            {"@type":"UnitPriceSpecification","price":"3290","priceCurrency":"XPF","priceType":"https://schema.org/ListPrice"}]}]}
        def page():
            return ('<script type="application/ld+json">'+json.dumps({"@graph":[p]})+'</script>'
                '<del aria-hidden="true"><span class="woocommerce-Price-amount amount"><bdi>3290<span class="woocommerce-Price-currencySymbol" translate="no">F</span></bdi></span></del>'
                '<ins aria-hidden="true"><span class="woocommerce-Price-amount amount"><bdi>2490<span class="woocommerce-Price-currencySymbol" translate="no">F</span></bdi></span></ins>'
                '<p class="stock in-stock">En stock</p>')
        today, observed = date(2026,12,29), "2026-12-29T07:30:00Z"
        row = a.parse(page(), url, today, observed)
        self.assertEqual((row.id,row.normal_price,row.promo_price,row.valid_until,row.locations),
                         (row_id,"3290","2490","2026-12-31",[LOCATION]))
        self.assertIsNone(a.parse(page(),url,date(2027,1,1),observed))
        self.assertIsNone(a.parse(page().replace("InStock","OutOfStock"),url,today,observed))
        for bad in [page().replace("3290<span","3390<span"),page().replace("099096.jpg","199096.jpg"),
                    page().replace('"priceCurrency": "XPF"','"priceCurrency": "USD"'),
                    page().replace('TAHITI PAS CHER','Unknown')]:
            with self.assertRaises(ValueError):
                a.parse(bad,url,today,observed)

    def test_access_failure_stops_new_discovery(self):
        from datetime import date
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from urllib.error import HTTPError
        from unittest.mock import patch
        from tooling.pretio_crawler.adapters import pf_tahiti_pas_cher as m
        a = m.PfTahitiPasCherAdapter()
        urls = (m.BASE+"/boutique/a/one/", m.BASE+"/boutique/a/two/")
        listing = "".join(f'<a href="{u}">item</a>' for u in urls)
        with TemporaryDirectory() as temp:
            root = Path(temp)
            (root/"pretio/promos/highlights/global").mkdir(parents=True)
            (root/"pretio/promos/catalog_app.json").write_text(json.dumps({"items":[{"id":a.catalog_id,"url":m.CATALOG,"locations":[m.LOCATION]}]}))
            (root/"pretio/promos/highlights/global/PF.json").write_text('{"items":[]}')
            for code in (403, 429, 503):
                with patch.object(m, "_page", side_effect=[listing, HTTPError(urls[0],code,"denied",None,None)]) as page, patch.object(m, "sleep"):
                    with self.assertRaises(HTTPError):
                        a.fetch(root,date(2026,12,29))
                    self.assertEqual(page.call_count,2)
            from types import SimpleNamespace
            with patch.object(m,"_page", side_effect=[listing,"detail"]), patch.object(m,"sleep"), patch.object(a,"parse", return_value=SimpleNamespace(image_url=m.BASE+"/wp-content/uploads/099096.jpg")) as parse, patch.object(m,"_image_live",return_value=False):
                with self.assertRaises(m._ImageUnavailable):
                    a.fetch(root,date(2026,12,29))
                self.assertEqual(parse.call_count,1)


class RoLorimerAdapterTest(unittest.TestCase):
    def test_exact_reviewed_pdp_and_campaign(self):
        import json
        from datetime import date
        from html import escape
        from tooling.pretio_crawler.adapters.ro_lorimer import RoLorimerAdapter, REVIEWED, BASE, LOCATION, _dates
        a=RoLorimerAdapter()
        start,end=_dates("Oferte valabile în perioada 2 DECEMBRIE 2026 - 11 IANUARIE 2027, în limita stocului disponibil.")
        self.assertEqual((start,end),(date(2026,12,2),date(2027,1,11)))
        with self.assertRaises(ValueError):
            _dates("Oferte valabile în perioada 2 DECEMBRIE 2026 - 11 IANUARIE 2028, în limita stocului disponibil.")
        for sku,(slug,title,qty,filename,*_) in REVIEWED.items():
            url=BASE+"/product/"+slug+"/"
            image=BASE+"/wp-content/uploads/2026/12/"+filename
            listing=f'<a href="{url}">product</a>'
            p={"@type":"Product","@id":url+"#product","url":url,"sku":sku,"name":title,"description":"CANTITATE: "+qty,
               "image":image,"offers":[{"url":url,"priceCurrency":"RON","price":"8.49","availability":"https://schema.org/InStock",
               "seller":{"name":"LORIMER Supermarket »","url":BASE},
               "priceSpecification":[{"@type":"UnitPriceSpecification","priceCurrency":"RON","price":"11.30","priceType":"https://schema.org/ListPrice"},
               {"@type":"UnitPriceSpecification","priceCurrency":"RON","price":"8.49"}]}]}
            detail='<script type="application/ld+json">'+json.dumps({"@graph":[p]})+'</script>'
            detail+=f'<h1 class="product_title entry-title">{escape(title)}</h1><p class="price">'
            for tag,v in [("del","11,30"),("ins","8,49")]:
                detail+=f'<{tag} aria-hidden="true"><span class="amount"><bdi>{v}&nbsp;<span>lei</span></bdi></span></{tag}>'
            detail+='</p><a href="'+BASE+'/product-category/promotii-lunare/" rel="tag">Monthly</a>'
            args=(sku,start,end,"2026-12-29T15:30:00Z")
            row=a.parse(listing,detail,*args)
            self.assertEqual((row.normal_price,row.promo_price,row.valid_until,row.locations,row.image_url),("11.30","8.49","2027-01-11",[LOCATION],image))
            self.assertIsNone(a.parse("",detail,*args))
            self.assertIsNone(a.parse(listing,detail.replace("InStock","OutOfStock"),*args))
            self.assertIsNone(a.parse(listing,detail.replace("ListPrice","OtherPrice"),*args))
            for broken in [detail.replace("11,30","12,30"),detail.replace("RON","USD"),
                           detail.replace(image,"https://example.com/a.png"),detail.replace("CANTITATE: ","OTHER: "),
                           detail.replace('rel="tag"','rel="else"')]:
                with self.assertRaises(ValueError):
                    a.parse(listing,broken,*args)

class TestPlMagiaKuchni(unittest.TestCase):
    def test_exact_gross_price_campaign_and_rejections(self):
        from .adapters.pl_magia_kuchni import PlMagiaKuchniAdapter, BASE, REVIEWED, LOCATION
        from datetime import date
        a = PlMagiaKuchniAdapter()
        for sku, (path, title, filename) in REVIEWED.items():
            image = BASE + "/userdata/public/gfx/" + filename
            listing = (f'<product-tile product-id="{sku}" name="{title}" price="85.13" '
                       f'producer="Pan Ducale" currency="PLN" list="roster-product-promotions-999">'
                       f'<a href="{path}">product</a> Cena promocyjna 85,13 zł '
                       'Cena regularna: 94,59 zł Najniższa cena: 94,59 zł</product-tile>')
            docs = [{"name": title}, {"brand":{"name":"Pan Ducale"}}, {"image":[image]},
                    {"potentialAction":{"seller":{"name":"Magia Kuchni"}}},
                    {"offers":{"@id":path,"price":85.13,"priceCurrency":"PLN","valueAddedTaxIncluded":True,
                               "validFrom":"2026-12-11","validThrough":"2026-12-31","priceValidUntil":"2026-12-31"}},
                    {"offers":{"@id":path,"availability":"https://schema.org/InStock"}},
                    {"offers":{"@id":path,"shippingDetails":[{"shippingDestination":{"addressCountry":"PL"}}]}}]
            detail = "".join('<script type="application/ld+json">'+json.dumps(dict(d, **{"@id":path}))+'</script>' for d in docs)
            detail += (f'<h-tab-panel name="price-gross-{sku}" class="js__product-price-gross">'
                       f'<h-tab-panel class="js__product-price" name="shop-current-currency-{sku}">'
                       '<span class="js__special-offer-price-value">85,13 zł</span>'
                       'Najniższa cena z 30 dni przed obniżką:'
                       '<span class="js__price__value_inactive">94,59 zł</span>'
                       '<span class="js__special-offer-duration-value">Promocja trwa do 31 grudnia 2026</span>'
                       '</h-tab-panel></h-tab-panel>')
            args = (sku,date(2026,12,30),"2026-12-30T04:29:00Z")
            row = a.parse(listing,detail,*args)
            self.assertEqual((row.normal_price,row.promo_price,row.valid_until,row.locations,row.image_url),
                             ("94.59","85.13","2026-12-31",[LOCATION],image))
            self.assertIsNone(a.parse("",detail,*args))
            self.assertIsNone(a.parse(listing,detail.replace("InStock","OutOfStock"),*args))
            self.assertIsNone(a.parse(listing,detail,sku,date(2027,1,1),args[-1]))
            self.assertIsNone(a.parse(listing,detail,sku,date(2026,12,10),args[-1]))
            for broken in [detail.replace('85,13 zł','81,08 zł'),
                           detail.replace('"PLN"','"EUR"'),detail.replace('"valueAddedTaxIncluded": true','"valueAddedTaxIncluded": false'),
                           detail.replace('31 grudnia','30 grudnia'),detail.replace(image,'https://example.com/other.png'),
                           detail.replace('"addressCountry": "PL"','"addressCountry": "DE"')]:
                with self.assertRaises(ValueError):
                    a.parse(listing,broken,*args)

class TestPhGlobalPacific(unittest.TestCase):
    def test_exact_metro_manila_variant_and_prices(self):
        from .adapters.ph_global_pacific import PhGlobalPacificAdapter, BASE, REVIEWED, LOCATION
        a=PhGlobalPacificAdapter()
        for slug,(pid,vid,sku,name,filename) in REVIEWED.items():
            path="/products/"+slug
            url=BASE+path+"?variant="+vid
            image=BASE+"/cdn/shop/files/"+filename+"?v=1&width=1024"
            listing=(f'<product-card><a href="{path}">{name}</a> On sale Sale price From ₱350.00 '
                     'Regular price ₱566.00</product-card>')
            d={"@type":"Product","productID":int(pid),"name":name,"url":BASE+path,"sku":sku,
               "weight":{"value":0.35},"image":{"url":image},
               "offers":[{"url":url,"sku":sku,"name":"PER PIECE","priceCurrency":"PHP","price":350,
                          "availability":"https://schema.org/InStock","priceValidUntil":"2027-01-09"}]}
            detail='<script type="application/ld+json">'+json.dumps(d)+'</script>'
            detail+=f'<div class="product" data-tags="BAKING CHOCOLATES,METRO-MANILA"><input type="hidden" name="id" value="{vid}">'
            detail+=f'<price-list class="price-list price-list--lg "><sale-price form="product-form-{pid}-main">Sale price ₱350.00</sale-price>'
            detail+=f'<compare-at-price form="product-form-{pid}-main">Regular price ₱566.00</compare-at-price></price-list>'
            args=(slug,"2026-12-30T05:00:00Z")
            row=a.parse(listing,detail,*args)
            self.assertEqual((row.normal_price,row.promo_price,row.valid_until,row.locations,row.source_url),
                             ("566.00","350.00",None,[LOCATION],url))
            self.assertIsNone(a.parse("",detail,*args))
            self.assertIsNone(a.parse(listing,detail.replace("InStock","OutOfStock"),*args))
            for bad in [detail.replace("METRO-MANILA","METRO-CEBU"),detail.replace("PER PIECE","PER CASE"),
                        detail.replace('"PHP"','"USD"'),detail.replace('₱566.00','₱567.00'),
                        detail.replace(f'value="{vid}"','value="123"'),detail.replace(image,"https://example.com/photo.jpg")]:
                with self.assertRaises(ValueError):
                    a.parse(listing,bad,*args)

class TestAeAnvve(unittest.TestCase):
    def test_exact_sale_and_delivery_scope(self):
        from .adapters.ae_anvve import AeAnvveAdapter, BASE, REVIEWED, LOCATION
        a=AeAnvveAdapter()
        for slug,(variant,name,brand,size,filename) in REVIEWED.items():
            path="/products/"+slug
            url=BASE+path+"?variant="+variant
            image=BASE+"/cdn/shop/files/"+filename+"?v=1&width=1920"
            listing=f'<product-card><a href="{path}">{name}</a> {brand} Add to cart Sale price AED 9.00 Regular price AED 18.00</product-card>'
            d={"@type":"Product","@id":path+"#product","name":name,"url":BASE+path,"brand":{"name":brand},"image":image,
               "offers":{"url":url,"priceCurrency":"AED","price":"9.00","availability":"http://schema.org/InStock"}}
            detail='<script type="application/ld+json">'+json.dumps(d)+'</script>'
            detail+=f'<input type="hidden" name="id" value="{variant}">'
            prices='<price-list class="price-list price-list--product">Sale price AED 9.00 Regular price AED 18.00</price-list>'
            detail+=prices+prices+"Across Dubai, Sharjah &amp; Abu Dhabi"
            args=(slug,"2026-12-30T05:30:00Z")
            row=a.parse(listing,detail,*args)
            self.assertEqual((row.normal_price,row.promo_price,row.locations,row.source_url,row.valid_until),
                             ("18.00","9.00",[LOCATION],url,None))
            self.assertIsNone(a.parse("",detail,*args))
            self.assertIsNone(a.parse(listing,detail.replace("InStock","OutOfStock"),*args))
            for bad in [detail.replace("Across Dubai, Sharjah &amp; Abu Dhabi","Across Sharjah"),
                        detail.replace('"AED"','"USD"'),detail.replace('AED 18.00','AED 20.00',1),
                        detail.replace(f'value="{variant}"','value="1"'),detail.replace(image,"https://example.com/photo.png")]:
                with self.assertRaises(ValueError):
                    a.parse(listing,bad,*args)

class TestZaLooters(unittest.TestCase):
    def test_reviewed_clearance(self):
        from .adapters.za_looters import ZaLootersAdapter, BASE, REVIEWED, LOCATION
        a = ZaLootersAdapter()
        for slug, (sku,title,size,image_path) in REVIEWED.items():
            url = BASE+"/products/"+slug+"/"
            image = BASE+"/wp-content/uploads/"+image_path
            pair = "".join(f'<{tag}><span class="woocommerce-Price-amount amount"><bdi><span class="woocommerce-Price-currencySymbol">&#82;</span>{price}</bdi></span></{tag}>' for tag,price in (("del","14.90"),("ins","9.90")))
            listing = f'<a href="{url}" class="woocommerce-LoopProduct-link woocommerce-loop-product__link">Sale! {title}{pair}</a>'
            product = {"@type":"Product","sku":sku,"name":title+" - Looters Warehouse","@id":url+"#richSnippet","image":[{"url":image}],"offers":{"@type":"Offer","url":url,"price":"9.90","priceCurrency":"ZAR","availability":"http://schema.org/InStock","seller":{"name":"Looters","url":BASE},"shippingDetails":[{"shippingDestination":{"addressCountry":"ZA","addressRegion":["WC","EC","FS","GP","KZN","LP","MP","NC","NW"]}}]}}
            detail = '<script type="application/ld+json">'+json.dumps({"@graph":[product]})+'</script><p class="price">'+pair+'</p>'
            args=(slug,"2026-12-30T06:00:00Z")
            row=a.parse(listing,detail,*args)
            self.assertEqual((row.normal_price,row.promo_price,row.valid_until,row.locations),("14.90","9.90",None,[LOCATION]))
            self.assertIsNone(a.parse("",detail,*args))
            self.assertIsNone(a.parse(listing,detail.replace("InStock","OutOfStock"),*args))
            for bad in [detail.replace('"ZAR"','"USD"'),detail.replace('"WC", ',''),
                        detail.replace(image,"https://example.com/other.webp"),detail.replace("14.90","15.90")]:
                with self.assertRaises(ValueError):
                    a.parse(listing,bad,*args)

class MomsHarvestAdapterTest(unittest.TestCase):
    def fixture(self):
        from urllib.parse import unquote
        from tooling.pretio_crawler.adapters.in_moms_harvest import BASE, APP_ID, REVIEWED
        ident = next(iter(REVIEWED))
        url,pid,vid,title,sku,image,_,_ = REVIEWED[ident]
        slug = unquote(url.split("/product-page/", 1)[1])
        inventory = {"status": "in_stock"}
        variant = {"id":vid,"sku":sku or None,"isVisible":True,"optionsSelections":[],
                   "availableForPreOrder":False,"subscriptionPlans":{"list":[]},
                   "automaticDiscount":None,"surcharge":0,"inventory":inventory.copy(),
                   "price":2870,"comparePrice":2700,"hasDiscount":True}
        product = {"id":pid,"name":title,"sku":sku,"urlPart":slug,"currency":"INR",
                   "isVisible":True,"productType":"physical","options":[],"customTextFields":[],
                   "fileFields":[],"subscriptionPlans":{"list":[],"oneTimePurchase":None},
                   "productItems":[variant],"media":[{"fullUrl":image}],"isInStock":True,
                   "inventory":inventory.copy(),"price":2870,"discountedPrice":2700,"comparePrice":2700}
        doc = {"@type":"Product","name":title,"sku":sku or None,"image":[{"contentUrl":image}],
               "offers":{"@type":"Offer","url":unquote(url),"priceCurrency":"INR","price":"2700",
                         "availability":"https://schema.org/InStock",
                         "seller":{"@type":"Organization","name":"MOM'S HARVEST","sameAs":BASE}}}
        return ident, product, doc, slug

    def page(self, product, doc, slug):
        from tooling.pretio_crawler.adapters.in_moms_harvest import APP_ID
        warm = {"appsWarmupData":{APP_ID:{"productPage_INR_"+slug:{"catalog":{"product":product}}}}}
        return ('<script type="application/json" id="wix-warmup-data">'+json.dumps(warm)+'</script>'
                '<script type="application/ld+json">'+json.dumps(doc)+'</script>')

    def test_national_exact_price_variant_and_image(self):
        from tooling.pretio_crawler.adapters.in_moms_harvest import InMomsHarvestAdapter, LOCATION
        ident,p,d,slug = self.fixture()
        adapter = InMomsHarvestAdapter()
        observed = "2026-12-26T15:00:00Z"
        listing = f'<a href="{d["offers"]["url"]}">{p["name"]} Regular Price ₹2,870.00 Sale Price ₹2,700.00</a>'
        row = adapter.parse(listing,self.page(p,d,slug),ident,observed)
        variant = p["productItems"][0]
        empty_plans = dict(p, productItems=[dict(variant, subscriptionPlans={})])
        self.assertEqual(adapter.parse(listing,self.page(empty_plans,d,slug),ident,observed), row)
        for plans in (None, {"list":[{"id":"subscription"}]}, {"list":[], "unknown":True}):
            with self.subTest(plans=plans), self.assertRaises(ValueError):
                adapter.parse(listing,self.page(dict(p,productItems=[dict(variant,subscriptionPlans=plans)]),d,slug),ident,observed)
        with self.assertRaises(ValueError):
            adapter.parse(listing,self.page(dict(empty_plans,subscriptionPlans={"list":[{"id":"subscription"}],"oneTimePurchase":None}),d,slug),ident,observed)
        self.assertEqual((row.id,row.normal_price,row.promo_price,row.currency),
                         (ident,"2870","2700","INR"))
        self.assertEqual(row.locations,[LOCATION])
        self.assertIsNone(row.valid_until)
        for key,val in [("currency","USD"),("productItems",[]),("isInStock",False),("media",[]),
                        ("comparePrice",2699),("options",["variant"])]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                adapter.parse(listing,self.page(dict(p,**{key:val}),d,slug),ident,observed)
        for key,val in [("price","2699"),("availability","https://schema.org/OutOfStock"),("priceCurrency","USD")]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                adapter.parse(listing,self.page(p,dict(d,offers=dict(d["offers"],**{key:val})),slug),ident,observed)
        with self.assertRaises(ValueError):
            adapter.parse(listing,self.page(dict(p,productItems=[dict(p["productItems"][0],hasDiscount=False)]),d,slug),ident,observed)

        self.assertIsNone(adapter.parse("",self.page(p,d,slug),ident,observed))
        with self.assertRaises(ValueError):
            adapter.parse(listing.replace("2,700.00","2,699.00"),self.page(p,d,slug),ident,observed)

class TestRsBiospajz(unittest.TestCase):
    def test_exact_price_stock_and_identity(self):
        from .adapters.rs_biospajz import RsBiospajzAdapter, BASE, REVIEWED, LOCATION
        a=RsBiospajzAdapter()
        for slug,(sku,title,weight,filename) in REVIEWED.items():
            path="/proizvod/"+slug
            url=BASE+path
            image=BASE+"/uploads/store/products/images/"+filename
            listing=f'<a href="{path}">{title}<span class="price-old">520 RSD</span><span class="price-current">442 RSD</span><button aria-label="Dodaj u korpu">Dodaj</button></a>'
            p={"@type":"Product","@id":url+"#product","url":url,"name":title,"sku":sku,"image":image,"brand":{"name":"Bio Špajz"},"weight":{"value":weight,"unitText":"g"},"offers":{"@type":"Offer","url":url,"price":442,"priceCurrency":"RSD","availability":"https://schema.org/InStock","seller":{"@id":BASE+"/#organization"}}}
            detail='<script type="application/ld+json">'+json.dumps({"@graph":[p]})+'</script><span class="text-3xl font-bold text-[var(--color-primary)]">442 RSD</span><span class="text-lg text-gray-500 line-through">520 RSD</span> Dostupno <!--[-->(4 komada)<!--]--> PDV uključen'
            args=(slug,"2026-12-30T07:28:00Z")
            row=a.parse(listing,detail,*args)
            self.assertEqual((row.normal_price,row.promo_price,row.locations,row.valid_until),("520.00","442.00",[LOCATION],None))
            self.assertIsNone(a.parse("",detail,*args))
            self.assertIsNone(a.parse(listing,detail.replace("InStock","OutOfStock"),*args))
            for bad in [detail.replace('"RSD"','"EUR"'),detail.replace(image,"https://example.com/p.jpg"),detail.replace("442 RSD","440 RSD"),detail.replace("4 komada","0 komada"),detail.replace("PDV uključen","PDV nepoznat")]:
                with self.assertRaises(ValueError):
                    a.parse(listing,bad,*args)

class TestUsMiCasa(unittest.TestCase):
    def test_exact_price_unit_stock_and_scope(self):
        from .adapters.us_micasa import UsMiCasaAdapter, APP_ID, BASE, URL, IMAGE, TITLE, DESCRIPTION, LOCATIONS
        a=UsMiCasaAdapter()
        variant={"id":"cf72c94e-50f9-4db0-8fb0-8bc380c2aacd","sku":"4032","isVisible":True,
                 "optionsSelections":[],"availableForPreOrder":False,"subscriptionPlans":{"list":[]},"automaticDiscount":None,"surcharge":0,
                 "inventory":{"status":"in_stock"},"price":1.09,"comparePrice":0.89,"hasDiscount":True}
        p={"id":"c5e31e15-a2c5-0da3-1eec-8a0550ccceb7","name":TITLE,"sku":"4032","urlPart":"watermelon-sandia",
           "currency":"USD","isVisible":True,"productType":"physical","options":[],"customTextFields":[],"fileFields":[],
           "subscriptionPlans":{"list":[],"oneTimePurchase":None},"productItems":[variant],"media":[{"fullUrl":IMAGE}],
           "isInStock":True,"inventory":{"status":"in_stock"},"price":1.09,"discountedPrice":0.89,"comparePrice":0.89}
        doc={"@type":"Product","name":TITLE,"sku":"4032","description":DESCRIPTION,"image":[{"contentUrl":IMAGE}],
             "offers":{"@type":"Offer","url":URL,"priceCurrency":"USD","price":"0.89","availability":"https://schema.org/InStock",
                       "seller":{"@type":"Organization","name":"Mi Casa Market","sameAs":BASE}}}
        def page(product=p, d=doc):
            w={"appsWarmupData":{APP_ID:{"productPage_USD_watermelon-sandia":{"catalog":{"product":product}}}}}
            return '<script type="application/json" id="wix-warmup-data">'+json.dumps(w)+'</script><script type="application/ld+json">'+json.dumps(d)+'</script>'
        listing=f'<a href="{URL}">Especial</a><a href="{URL}">{TITLE} Regular Price $1.09 Sale Price $0.89</a>'
        observed="2026-12-30T09:28:02Z"
        r=a.parse(listing,page(),observed)
        self.assertEqual((r.id,r.normal_price,r.promo_price,r.locations,r.package_size,r.valid_until),("obs24-micasa-us-4032","1.09","0.89",LOCATIONS,"per lb",None))
        self.assertFalse(r.is_countrywide)
        self.assertIsNone(a.parse("",page(),observed))
        self.assertIsNone(a.parse(listing,page(dict(p,isInStock=False)),observed))
        for bad in [page(dict(p,currency="EUR")),page(dict(p,productItems=[dict(variant,price=1.19)])),page(dict(p,productItems=[dict(variant,automaticDiscount={"id":"x"})])),page(p,dict(doc,description="each")),page(p,dict(doc,image=[])),page(p,dict(doc,offers=dict(doc["offers"],price="0.79")))]:
            with self.assertRaises(ValueError):
                a.parse(listing,bad,observed)
        with self.assertRaises(ValueError):
            a.parse(listing.replace("$0.89","$0.79"),page(),observed)

class TestChMahler(unittest.TestCase):
    def test_reviewed_prices_identity_and_stock(self):
        from .adapters.ch_mahler import ChMahlerAdapter, BASE, REVIEWED, LOCATION
        a=ChMahlerAdapter()
        for pid,(path,title,sku,gtin,weight,filename) in REVIEWED.items():
            url=BASE+"/de/"+path; image=BASE+"/"+filename
            listing=f'<article data-id-product="{pid}" data-id-product-attribute="0"><a href="{url}">{title}<img src="{image}"></a> {weight}<span class="price">CHF 4.00</span><span class="price-old">statt CHF 5.00</span></article>'
            p={"@type":"Product","name":title,"sku":sku,"gtin13":gtin,"image":image,"brand":{"name":"Mahler Eigenmarke"},"offers":{"@type":"Offer","url":url,"priceCurrency":"CHF","sku":sku,"gtin13":gtin,"seller":{"name":"Mahler &amp; Co."},"price":"4.00","availability":"http://schema.org/InStock","priceValidUntil":"2027-01-14"}}
            detail='<script type="application/ld+json">'+json.dumps(p)+'</script><span class="current-price-display price current-price-discount">CHF 4.00</span><span class="regular-price">statt CHF 5.00</span> Artikel: '+sku+' / an Lager Beutel/'+weight+' In den Warenkorb'
            args=(pid,"2026-12-30T10:30:04Z")
            r=a.parse(listing,detail,*args)
            self.assertEqual((r.normal_price,r.promo_price,r.locations,r.package_size,r.valid_until),("5.00","4.00",[LOCATION],weight,None))
            self.assertEqual(r.barcode,gtin)
            self.assertIsNone(a.parse("",detail,*args))
            self.assertIsNone(a.parse(listing,detail.replace("InStock","OutOfStock"),*args))
            for bad in (detail.replace("CHF","EUR"),detail.replace(image,"https://example.com/img.jpg"),detail.replace("CHF 4.00","CHF 3.00"),detail.replace("an Lager","ausverkauft"),detail.replace("Beutel/"+weight,"Beutel/999g")):
                with self.assertRaises(ValueError):
                    a.parse(listing,bad,*args)

    def test_fetch_passes_each_reviewed_product_id(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from .adapters.ch_mahler import ChMahlerAdapter, LISTING, LOCATION, REVIEWED
        a=ChMahlerAdapter()
        with TemporaryDirectory() as tmp:
            root=Path(tmp); p=root/"pretio/promos/catalog_app.json"; p.parent.mkdir(parents=True)
            p.write_text(json.dumps({"items":[{"id":a.catalog_id,"url":LISTING,"locations":[LOCATION]}]}))
            with patch("tooling.pretio_crawler.adapters.ch_mahler._page",return_value="schweizweit CHF 9.90 CHF 50.00"), patch("tooling.pretio_crawler.adapters.ch_mahler.sleep"), patch.object(a,"parse",return_value=None) as parse:
                self.assertEqual(a.fetch(root,None),[])
                self.assertEqual([call.args[2] for call in parse.call_args_list],list(REVIEWED))

class TestTrGuzel(unittest.TestCase):
    def test_campaign_identity_price_and_stock(self):
        from .adapters.tr_guzel import TrGuzelAdapter, BASE, RETAILER, REVIEWED, LOCATION
        a=TrGuzelAdapter()
        for sku,(path,title,variant,size,filename) in REVIEWED.items():
            image=BASE+"/cdn/shop/files/"+filename
            url=BASE+"/products/"+path
            prices='<span class="price__current">4.00TL</span><s class="price__was">5.00TL</s>'
            card=f'<product-card><a href="/products/{path}">{title}<img src="{image}"></a><product-form data-variant-id="{variant}"><button data-add-to-cart-text="+ Sepete Ekle">İndirim</button></product-form>{prices}</product-card>'
            listing='<h2>Güzel Kampanyalar</h2><carousel-slider>'+card+'</carousel-slider>'
            doc={"@type":"Product","sku":sku,"name":title,"brand":{"name":RETAILER},"image":image,"offers":{"@type":"Offer","url":url+"?variant="+variant,"priceCurrency":"TRY","availability":"http://schema.org/InStock","price":"4.00"}}
            detail='<script type="application/ld+json">'+json.dumps(doc)+'</script><div class="product-info__price"><div class="price price--on-sale"><div class="price__default">'+prices+'</div></div></div>'
            args=(sku,"2026-12-30T12:03:00Z")
            row=a.parse(listing,detail,*args)
            self.assertEqual((row.id,row.normal_price,row.promo_price,row.locations,row.valid_until),("obs24-guzel-tr-"+sku,"5.00","4.00",[LOCATION],None))
            self.assertIsNone(a.parse(listing.replace(card,""),detail,*args))
            self.assertIsNone(a.parse(listing,detail.replace("InStock","OutOfStock"),*args))
            for bad in [detail.replace('"TRY"','"EUR"'),detail.replace(image,"https://example.com/image.jpg"),detail.replace("4.00TL","3.00TL"),detail.replace('"price": "4.00"','"price": "3.00"')]:
                with self.assertRaises(ValueError):
                    a.parse(listing,bad,*args)
            with self.assertRaises(ValueError):
                a.parse(listing.replace("Güzel Kampanyalar","Other"),detail,*args)
            with self.assertRaises(ValueError):
                a.parse(listing.replace(variant,"999"),detail,*args)

    def test_fetch_scoped_dispatch(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from .adapters.tr_guzel import TrGuzelAdapter, LISTING, LOCATION, REVIEWED
        a=TrGuzelAdapter()
        with TemporaryDirectory() as tmp:
            root=Path(tmp); p=root/"pretio/promos/catalog_app.json";p.parent.mkdir(parents=True)
            p.write_text(json.dumps({"items":[{"id":a.catalog_id,"url":LISTING,"locations":[LOCATION]}]}))
            with patch("tooling.pretio_crawler.adapters.tr_guzel._page",return_value="Türkiye'nin her yerine Yurtiçi Kargo"),patch("tooling.pretio_crawler.adapters.tr_guzel.sleep"),patch.object(a,"parse",return_value=None) as parse:
                self.assertEqual(a.fetch(root,None),[])
                self.assertEqual([c.args[2] for c in parse.call_args_list],list(REVIEWED))


class TestAeOrganicFoods(unittest.TestCase):
    def test_dates_stock_and_identity(self):
        from .adapters.ae_organic_foods import AeOrganicFoodsAdapter, REVIEWED, CDN, LOCATION
        import json
        a = AeOrganicFoodsAdapter()
        slug = "chiquita-organic-banana-pack"
        uuid, sku, suffix, raw_name, name, size, filename = REVIEWED[slug]
        row = {"id": uuid, "slug": slug, "name": raw_name, "sku": sku,
               "notOrganic": False, "stock": 80, "minStockToSell": 1,
               "price": 15.85, "images": [{"url": CDN+uuid+"/"+filename}],
               "discount": {"start": "2026-12-01 20:00:00", "end": "2027-01-31 19:59:59", "price": 12.68}}
        def page():
            return "<script>self.__next_f.push("+json.dumps([1,json.dumps(row,separators=(",",":"))])+")</script>"
        now = "2026-12-30T19:30:00Z"
        offer = a.parse(page(), slug, now)
        self.assertEqual(offer.id, f"organic-foods-cafe-ae-{sku}-{suffix}")
        self.assertEqual((offer.normal_price, offer.promo_price, offer.valid_until, offer.locations),
                         ("15.85","12.68","2027-01-31",[LOCATION]))
        self.assertIsNone(a.parse(page(), slug, "2027-01-31T20:00:00Z"))
        self.assertIsNone(a.parse(page(), slug, "2026-11-30T19:00:00Z"))
        row["stock"] = 53.6
        self.assertEqual(a.parse(page(), slug, now).id, offer.id)
        for stock in (0, 0.9, -0.1):
            row["stock"] = stock
            self.assertIsNone(a.parse(page(), slug, now))
        for stock in (True, "53.6", None, float("nan"), float("inf")):
            row["stock"] = stock
            with self.subTest(stock=stock), self.assertRaises(ValueError):
                a.parse(page(), slug, now)
        row["stock"] = 80
        row["discount"]["price"] = 15.84
        self.assertIsNone(a.parse(page(), slug, now))
        row["discount"]["price"] = 12.68
        row["discount"]["end"] = "2027-01-31 19:00:00"
        partial = a.parse(page(), slug, now)
        self.assertEqual(partial.valid_until, "2027-01-30")
        self.assertIn("retailer ends 31 Jan 23:00 Dubai", partial.product_name)
        # On the partial final local day, the inclusive date-only feed cannot
        # safely display the offer, even before the actual 23:00 cutoff.
        self.assertIsNone(a.parse(page(), slug, "2027-01-31T10:00:00Z"))
        row["sku"] = "wrong"
        with self.assertRaises(ValueError):
            a.parse(page(), slug, now)


    def test_nonweighed_stock_must_be_integer(self):
        from .adapters.ae_organic_foods import AeOrganicFoodsAdapter, REVIEWED, CDN
        import json
        slug = "organic-avocado-hass-2pcs"
        uuid, sku, _, raw_name, _, _, filename = REVIEWED[slug]
        row = {"id": uuid, "slug": slug, "name": raw_name, "sku": sku,
               "notOrganic": False, "stock": 5.5, "minStockToSell": 3,
               "price": 16.54, "images": [{"url": CDN+uuid+"/"+filename}],
               "discount": {"start":"2025-03-14 14:00:00", "end":"2027-01-31 19:59:59", "price":13.23}}
        page = "<script>self.__next_f.push("+json.dumps([1,json.dumps(row,separators=(",",":"))])+")</script>"
        with self.assertRaises(ValueError):
            AeOrganicFoodsAdapter().parse(page,slug,"2026-12-31T22:31:00Z")

class XmarketAdapterTest(unittest.TestCase):
    def test_recognises_explicit_empty_promotion_page(self):
        from .adapters.py_xmarket import PyXmarketAdapter, LISTING
        a = PyXmarketAdapter()
        canonical = f'<link rel="canonical" href="{LISTING}">'
        empty = canonical+'<div class="collection collection--empty w-full text-center" id="product-grid"><h3>No se encontró ningún producto</h3></div>'
        self.assertTrue(a.listing_empty(empty))
        self.assertFalse(a.listing_empty(canonical+'<a href="/products/offer">Offer</a>'))
        for bad in ("",canonical,empty+'<a href="/products/offer">Offer</a>',empty.replace(LISTING,"https://example.com/")):
            with self.assertRaises(ValueError):
                a.listing_empty(bad)

    def test_exact_factual_price_and_date(self):
        from tooling.pretio_crawler.adapters.py_xmarket import PyXmarketAdapter, REVIEWED, BASE
        adapter = PyXmarketAdapter()
        row = REVIEWED[0]
        vid, path, name, _, image_path, _ = row
        url = BASE + "/products/" + path
        def fixture():
            return {"@type":"Product", "name":name, "url":url,
                    "image":[BASE+"/cdn/shop/files/"+image_path+"&width=1920"],
                    "brand":{"name":"Genérico"}, "offers":[{"@type":"Offer",
                    "url":url+"?variant="+vid, "itemCondition":"https://schema.org/NewCondition",
                    "priceCurrency":"PYG", "price":6000, "availability":"https://schema.org/InStock",
                    "validFrom":"2026-11-20", "priceValidUntil":"2026-12-31",
                    "shippingDetails":{"shippingDestination":{"addressCountry":"PY"},
                                       "shippingRate":{"currency":"PYG"}}}]}
        def page(doc, current="6.000"):
            return ('<script type="application/ld+json">'+json.dumps(doc)+'</script>'
                    '<span class="xm-pricebox__compare">10.000Gs</span>'
                    '<span class="xm-pricebox__current">'+current+'Gs</span>')
        today = date(2026,12,31)
        observed = "2026-12-31T10:29:35Z"
        offer = adapter.parse(page(fixture()),row,today,observed)
        self.assertEqual((offer.normal_price, offer.promo_price, offer.valid_until),("10000","6000",None))
        self.assertEqual(offer.id, "obs24-xmarket-py-"+vid)
        rollover=fixture(); rollover["offers"][0]["priceValidUntil"]="2027-12-31"
        refreshed=adapter.parse(page(rollover),row,date(2027,1,1),"2027-01-01T03:05:42Z")
        self.assertIsNone(refreshed.valid_until)
        self.assertIsNone(refreshed.valid_from)
        self.assertEqual(refreshed.observed_at,"2027-01-01T03:05:42Z")
        self.assertIsNone(adapter.parse(page(fixture()),row,date(2027,1,1),observed))
        with self.assertRaises(ValueError):
            adapter.parse(page(fixture(),"7.000"),row,today,observed)
        for key,value in [("priceCurrency","USD"),("itemCondition","https://schema.org/UsedCondition"),("url",url)]:
            doc=fixture();doc["offers"][0][key]=value
            with self.subTest(key=key),self.assertRaises(ValueError):
                adapter.parse(page(doc),row,today,observed)
        doc=fixture();doc["offers"][0]["availability"]="https://schema.org/OutOfStock"
        self.assertIsNone(adapter.parse(page(doc),row,today,observed))


class OhigginsAdapterTest(unittest.TestCase):
    def test_city_scope_and_price_contract(self):
        from tooling.pretio_crawler.adapters.cl_ohiggins import (
            ClOhigginsAdapter, BASE, REVIEWED, STORE_IDS, LOCATIONS, listing_prices)
        a = ClOhigginsAdapter()
        row = REVIEWED[0]
        sku, path, name, brand, _, ean = row
        url = BASE + "/" + path
        today = date(2026, 12, 31)
        observed = "2026-12-31T12:04:30Z"
        def listing():
            return ('<time dateTime="2026-12-31">31 diciembre</time><a data-map-store="pm"></a>'
                    f'<a class="product-link" href="/{path}?branch=pm"><h3>{name}</h3>'
                    '<div class="product-amount on-sale"><strong>$890</strong><s>$1.090</s></div></a>')
        def fixture():
            return {"@type": "Product", "sku": sku, "gtin13": ean, "name": name, "url": url,
                    "image": [BASE+f"/fotos/productos/{sku}/{ean}.webp"], "brand": {"name": brand},
                    "offers": {"@type":"Offer", "url":url, "priceCurrency":"CLP", "price":890,
                               "availability":"https://schema.org/InStoreOnly",
                               "itemCondition":"https://schema.org/NewCondition",
                               "availableAtOrFrom": [{"@id": x} for x in STORE_IDS]}}
        def page(doc, current="890"):
            return ('<script type="application/ld+json">'+json.dumps(doc)+'</script>'
                    f'<strong class="abc_sale">${current}</strong>'
                    '<s><span class="abc_visuallyHidden">Precio normal </span>$1.090</s>')
        prices = listing_prices(listing(), "pm", today, row)
        self.assertEqual(prices, (1090,890))
        offer = a.parse(page(fixture()), row, prices, observed)
        self.assertEqual(offer.locations, LOCATIONS)
        self.assertFalse(offer.is_countrywide)
        self.assertIsNone(offer.valid_until)
        self.assertEqual(offer.id, "obs24-ohiggins-cl-"+sku)
        with self.assertRaises(ValueError):
            listing_prices(listing(), "pm", date(2027,1,1), row)
        with self.assertRaises(ValueError):
            listing_prices(listing(), "pv", today, row)
        with self.assertRaises(ValueError):
            a.parse(page(fixture(), "900"), row, prices, observed)
        for key, value in [("availableAtOrFrom", []), ("priceCurrency","USD"),
                           ("availability","https://schema.org/OnlineOnly")]:
            doc = fixture()
            doc["offers"][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                a.parse(page(doc), row, prices, observed)
        doc = fixture()
        doc["offers"]["availability"] = "https://schema.org/OutOfStock"
        self.assertIsNone(a.parse(page(doc), row, prices, observed))


class HighwayImportersAdapterTest(unittest.TestCase):
    def test_observation_price_stock_and_identity(self):
        from tooling.pretio_crawler.adapters.na_highway_importers import NaHighwayImportersAdapter, BASE, REVIEWED, LOCATION
        a = NaHighwayImportersAdapter()
        row = REVIEWED[0]
        sku, slug, name, _, image, _ = row
        url = BASE+'/product/'+slug+'/'
        def doc():
            def spec(price):
                return {'@type':'UnitPriceSpecification', 'price':price,'priceCurrency':'NAD','valueAddedTaxIncluded':True}
            return {'@graph':[{'@type':'Product','@id':url+'#product','name':name,'sku':sku,'url':url,
                    'image':[BASE+'/wp-content/uploads/'+image], 'offers':[{'@type':'Offer','url':url,
                    'priceCurrency':'NAD','seller':{'name':a.retailer,'url':BASE},'price':'235.00',
                    'priceValidUntil':'2027-12-31','availability':'https://schema.org/InStock',
                    'shippingDetails':[{'shippingDestination':[{'addressCountry':'NA'}]}],
                    'priceSpecification':[spec('235.00'),dict(spec('295.00'),priceType='https://schema.org/ListPrice')]}]}]}
        def page(d, price='235.00', stock='20'):
            return ('<script type="application/ld+json">'+json.dumps(d)+'</script>'
                    '<p class="price"><del>295</del><span>Original price was: N&#36;295.00.</span>'
                    '<ins>235</ins><span>Current price is: N&#36;'+price+'.</span></p>'
                    '<p class="stock in-stock">'+stock+' in stock</p>')
        observed = '2026-12-31T14:32:27Z'
        item = a.parse(page(doc()),row,observed)
        self.assertEqual((item.normal_price,item.promo_price,item.locations,item.valid_until),('295.00','235.00',[LOCATION],None))
        self.assertEqual(item.id,'obs24-highway-importers-na-9431')
        self.assertIsNone(a.parse(page(doc(),stock='0'),row,observed))
        with self.assertRaises(ValueError):
            a.parse(page(doc(),price='236.00'),row,observed)
        d=doc();d['@graph'][0]['offers'][0]['availability']='https://schema.org/OutOfStock'
        self.assertIsNone(a.parse(page(d),row,observed))
        d=doc();d['@graph'][0]['offers'][0]['shippingDetails']=[]
        with self.assertRaises(ValueError):
            a.parse(page(d),row,observed)
        d=doc();d['@graph'][0]['image']=[]
        with self.assertRaises(ValueError):
            a.parse(page(d),row,observed)


class Home1raqAdapterTest(unittest.TestCase):
    def test_reviewed_iq_sale_page_contract(self):
        from tooling.pretio_crawler.adapters.iq_home1raq import (
            IqHome1raqAdapter, listing_prices, NAME, PATH, IMAGE, SHIPPING)
        a = IqHome1raqAdapter()
        loc = [{"type": "country", "country_code": "IQ", "country": "Iraq"}]
        observed = "2027-01-01T00:30:00Z"
        listing = (f'<h1>العروض والخصومات</h1>عدد النتائج: <a href="{PATH}">'
                   f'<span>عرض</span><h3>{NAME}</h3>'
                   '<span class="x line-through">٣٤٬٠٠٠</span>'
                   '<span class="font-black x">٢٩٬٠٠٠</span>دينار عراقي</a>')
        page = (f'<img src="{IMAGE}"><h1>{NAME}</h1>'
                '<a href="/products?promo=1">ضمن العروض</a>'
                '<p class="x line-through">٣٤٬٠٠٠<!-- --> د.ع</p>'
                '<span class="font-black x">٢٩٬٠٠٠</span>دينار عراقي'
                f'<p>{SHIPPING}</p><button type="button">أضف إلى السلة</button>'
                'منتجات مشابهة<button type="button">أضف إلى السلة</button>')
        prices = listing_prices(listing)
        self.assertEqual(prices, (34000, 29000))
        offer = a.parse(page, prices, observed, loc)
        self.assertEqual((offer.normal_price, offer.promo_price, offer.currency),
                         ("34000", "29000", "IQD"))
        self.assertEqual(offer.image_url, IMAGE)
        self.assertEqual(offer.locations, loc)
        self.assertIsNone(offer.valid_until)
        self.assertEqual(offer.observed_at, observed)
        self.assertIsNone(a.parse(page.replace('type="button"', 'type="button" disabled=""', 1),
                                  prices, observed, loc))
        self.assertIsNone(a.parse(page.replace("ضمن العروض", "منتج"), prices, observed, loc))
        for invalid in (page.replace(SHIPPING, "Baghdad only"),
                        page.replace("٢٩٬٠٠٠", "٢٨٬٠٠٠"),
                        page.replace(IMAGE, "https://example.com/image.webp"),
                        page.replace(NAME, "Different product"),
                        page.replace("دينار عراقي", "USD")):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                a.parse(invalid, prices, observed, loc)
        with self.assertRaises(ValueError):
            listing_prices(listing.replace(PATH, "/p/other"))
        with self.assertRaises(ValueError):
            listing_prices(listing.replace("٣٤٬٠٠٠", "٣٤٬٠"))


class WasagAdapterTest(unittest.TestCase):
    def test_reviewed_weighted_products(self):
        from tooling.pretio_crawler.adapters.pl_wasag import PlWasagAdapter, REVIEWED, BASE, LOCATION
        a = PlWasagAdapter()
        for sku, (path, title, retail_sku, stock, image, size) in REVIEWED.items():
            listing = (f'<div data-product-id="{sku}" class="product center row">'
                       f'<a href="{path}"><span class="productname">{title}</span>'
                       f'<img data-src="{image}?overlay=1"></a>'
                       '<p><em class="color">8,00 zł</em></p>'
                       '<p class="price__regular">Cena regularna:<del class="price__inactive">10,00 zł</del></p>'
                       '<strong class="price__inactive">10,00 zł</strong>'
                       f'<input value="{stock}" name="stock_id"><span class="unit">szt.</span>'
                       '<button class="addtobasket btn btn-red" type="submit">Do koszyka</button></div>')
            page = (f'<meta property="og:title" content="{title}"/>'
                    f'<meta property="og:image" content="{BASE+image}"/>'
                    f'<meta itemprop="sku" content="{retail_sku}"/>'
                    '<span>Wysyłka w:</span><span class="second">10 dni</span>'
                    '<div class="bottomborder row" itemprop="offers" itemscope itemtype="https://schema.org/Offer">'
                    f'<link itemprop="url" href="{BASE+path}">'
                    '<em class="main-price color">8,00 zł</em><del>10,00 zł</del>'
                    '<span class="none" itemprop="price">8.00</span>'
                    '<meta itemprop="priceCurrency" content="PLN">'
                    'Najniższa cena z 30 dni przed tą promocją:<strong class="js__omnibus-price">10,00 zł</strong>'
                    '<link itemprop="availability" href="https://schema.org/InStock"/>'
                    f'<form><input value="{stock}" name="stock_id"><input value="{sku}" name="product_id">'
                    '<span class="unit">szt.</span><button type="submit" class="addtobasket btn btn-red">Do koszyka</button></form>')
            observed = "2027-01-01T01:00:00Z"
            offer = a.parse(listing, page, sku, observed)
            self.assertEqual((offer.normal_price, offer.promo_price, offer.package_size, offer.locations),
                             ("10.00", "8.00", size, [LOCATION]))
            self.assertEqual(offer.observed_at, observed)
            self.assertIsNone(offer.valid_until)
            self.assertIsNone(a.parse(listing, page.replace("InStock", "OutOfStock"), sku, observed))
            self.assertIsNone(a.parse(listing.replace('price__inactive">10,00 zł</strong>', 'price__inactive">8,00 zł</strong>'),
                                      page.replace('js__omnibus-price">10,00 zł', 'js__omnibus-price">8,00 zł'), sku, observed))
            for invalid in (page.replace("PLN", "EUR"), page.replace("8.00", "7.00"), page.replace("10 dni", "20 dni"),
                            page.replace(BASE+image, "https://example.com/image.png")):
                with self.assertRaises(ValueError):
                    a.parse(listing, invalid, sku, observed)
            with self.assertRaises(ValueError):
                a.parse(listing.replace(f'data-product-id="{sku}"', 'data-product-id="999"'), page, sku, observed)

class TamayuzAdapterTest(unittest.TestCase):
    def test_reviewed_store_api_and_visible_scope(self):
        from .adapters.ae_tamayuz import AeTamayuzAdapter, BASE, PDP, IMAGE, THUMB, NAME, SKU
        from .adapters.ae_anvve import LOCATION
        from copy import deepcopy
        a = AeTamayuzAdapter()
        money = '<del aria-hidden="true"><span class="woocommerce-Price-amount amount"><bdi>65.00&nbsp;<span class="woocommerce-Price-currencySymbol">&#x62f;.&#x625;</span></bdi></span></del><ins aria-hidden="true"><span class="woocommerce-Price-amount amount"><bdi>50.00&nbsp;<span class="woocommerce-Price-currencySymbol">&#x62f;.&#x625;</span></bdi></span></ins>'
        listing = (f'<li class="product post-6689 sale instock purchasable product-type-simple"><a href="{PDP}">'
                   f'<img src="{THUMB}"><h2 class="woocommerce-loop-product__title">{NAME}</h2>{money}</a>'
                   f'<a data-product_id="6689" data-product_sku="{SKU}">Add to cart</a></li>')
        detail = (f'<img class="attachment-full size-full wp-image-6690" src="{IMAGE}">'
                  f'<h1 class="product_title entry-title">{NAME}</h1>{money}<span class="sku">{SKU}</span>'
                  f'<a href="{BASE}/weight/1000-ml/" rel="tag">1000 ML</a>'
                  '<form><button name="add-to-cart" value="6689" class="single_add_to_cart_button">Add to cart</button></form>')
        product = dict(id=6689, sku=SKU, name=NAME, permalink=PDP, type="simple", on_sale=True,
                       is_purchasable=True, is_in_stock=True,
                       attributes=[dict(taxonomy="pa_weight", has_variations=False, terms=[{"name":"1000 ML"}])],
                       images=[dict(id=6690, src=IMAGE, thumbnail=THUMB)],
                       prices=dict(currency_code="AED", currency_minor_unit=2, price_range=None,
                                   price="5000", sale_price="5000", regular_price="6500"))
        delivery = "Tamayuz Trading delivers across all major Dubai zones"
        observed = "2027-01-01T04:00:00Z"
        o = a.parse(listing, detail, product, delivery, observed)
        self.assertEqual((o.id, o.normal_price, o.promo_price, o.locations),
                         ("obs24-tamayuz-ae-6689", "65.00", "50.00", [LOCATION]))
        self.assertIsNone(o.valid_until)
        self.assertIsNone(a.parse(listing, detail, dict(product, is_in_stock=False), delivery, observed))
        for key, value in [
            ("sku", "OLO6"),
            ("attributes", [dict(taxonomy="pa_weight", has_variations=False, terms=[{"name":"150 gm"}])]),
            ("images", [dict(id=6690, src=IMAGE+"?different", thumbnail=THUMB)]),
            ("prices", dict(product["prices"], currency_code="USD")),
        ]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                a.parse(listing, detail, dict(product, **{key:value}), delivery, observed)
        for l, d, z in [(listing, detail.replace("50.00", "55.00"), delivery),
                        (listing, detail, "unverified delivery"),
                        (listing, detail.replace("1000 ML</a>", "150 gm</a>"), delivery)]:
            with self.assertRaises(ValueError):
                a.parse(l, d, product, z, observed)

class StraitsMarketAdapterTest(unittest.TestCase):
    def test_exact_current_offer_and_ambiguous_prices(self):
        from .adapters.sg_straits_market import SgStraitsMarketAdapter, PDP, IMAGE, NAME, LOCATION
        a = SgStraitsMarketAdapter()
        price = '<span>Original price was: &#036;18.50.</span><span>Current price is: &#036;14.80.</span>'
        listing = f'<li class="post-1373842 sale instock purchasable product-type-simple"><a href="{PDP}">{NAME}</a><a data-product_id="1373842" data-product_sku="TFN13">{price}{price}</a></li>'
        d = {"@type":"Product", "@id":PDP+"#product", "name":NAME, "sku":"TFN13", "image":IMAGE,
             "offers":[dict(url=PDP,priceCurrency="SGD",availability="http://schema.org/InStock",price="14.80")]}
        detail = f'<h1 class="product_title entry-title">{NAME}</h1><p class="price">{price}</p><script type="application/ld+json">'+json.dumps({"@graph":[d]})+'</script>'
        p = dict(id=1373842,sku="TFN13",name=NAME,permalink=PDP,type="simple",on_sale=True,
                 is_in_stock=True,is_purchasable=True,images=[dict(id=1373909,src=IMAGE,alt="Signature Catch crab meat claw 227g")],
                 prices=dict(currency_code="SGD",currency_minor_unit=2,price_range=None,price="1480",sale_price="1480",regular_price="1850"))
        delivery = "Singapore home delivery service for other residents living in Singapore"
        observed = "2027-01-01T05:30:00Z"
        o = a.parse(listing, detail, p, delivery, observed)
        self.assertEqual((o.id,o.normal_price,o.promo_price,o.locations),("obs24-straits-market-sg-tfn13","18.50","14.80",[LOCATION]))
        self.assertIsNone(o.valid_until)
        self.assertIsNone(a.parse(listing, detail, dict(p,is_in_stock=False),delivery,observed))
        with self.assertRaises(ValueError):
            a.parse(listing.replace(price+price,price+price.replace("14.80","15.80")),detail,p,delivery,observed)
        with self.assertRaises(ValueError):
            a.parse(listing,detail,dict(p,prices=dict(p["prices"],currency_code="USD")),delivery,observed)
        with self.assertRaises(ValueError):
            a.parse(listing,detail,p,"unverified delivery",observed)


class OlimpicaAdapterTest(unittest.TestCase):
    def test_exact_offer_and_fail_closed(self):
        from .adapters.co_olimpica import CoOlimpicaAdapter, PDP, IMAGE, NAME, SKU, SLUG, LOCATION
        a = CoOlimpicaAdapter()
        end = "2027-01-04T05:00:00Z"
        now = "2027-01-01T06:30:00Z"
        day = date(2027, 1, 1)
        terms = "nivel nacional; Puntos Olímpica; máximo 2 unidades"
        def product(sku):
            o = dict(sku=sku, seller={"name":"Olimpica"}, price=1760340, priceCurrency="COP",
                     availability="http://schema.org/InStock", itemCondition="http://schema.org/NewCondition",
                     priceValidUntil=end)
            return {"@type":"Product","@id":PDP,"mpn":SKU,"sku":sku,"name":NAME,"brand":{"name":"Haceb"},
                    "image":IMAGE,"offers":dict(priceCurrency="COP",lowPrice=1760340,highPrice=1760340,offerCount=1,offers=[o])}
        def script(obj):
            return '<script type="application/ld+json">'+json.dumps(obj)+'</script>'
        home = script({"@type":"ItemList","itemListElement":[{"item":product(SKU)}]}) + json.dumps({
            "$Product:sp-"+SKU+".priceRange.listPrice":{"highPrice":2933900,"lowPrice":2933900},
            "$Product:sp-"+SKU+".priceRange.sellingPrice":{"highPrice":1760340,"lowPrice":1760340}})
        native = {"Price":1760340,"ListPrice":2933900,"PriceWithoutDiscount":1760340,
                  "AvailableQuantity":8,"PriceValidUntil":end}
        key = "$Product:"+SLUG+".items.0.sellers.0.commertialOffer"
        detail = script(product("0"+SKU)) + json.dumps({key:native})
        o = a.parse(home, detail, terms, now, day)
        self.assertEqual((o.normal_price, o.promo_price, o.valid_until, o.locations),
                         ("2933900", "1760340", "2027-01-03", [LOCATION]))
        self.assertIsNone(a.parse(home, detail.replace('"AvailableQuantity": 8','"AvailableQuantity": 0'), terms, now, day))
        self.assertIsNone(a.parse(home, detail, terms, "2027-01-04T05:00:01Z", date(2027,1,4)))
        self.assertIsNone(a.parse(home.replace(end,"2027-02-04T05:00:00Z"),
                                  detail.replace(end,"2027-02-04T05:00:00Z"),terms,now,day))
        with self.assertRaises(ValueError):
            a.parse(home.replace("2933900","2933000"),detail,terms,now,day)
        with self.assertRaises(ValueError):
            a.parse(home,detail.replace(end,"2027-01-05T05:00:00Z"),terms,now,day)
        with self.assertRaises(ValueError):
            a.parse(home,detail,"region unknown",now,day)
        with self.assertRaises(ValueError):
            a.parse(home,detail.replace(IMAGE,"https://www.olimpica.com/wrong.jpg"),terms,now,day)
        with self.assertRaises(ValueError):
            a.parse(home,detail+json.dumps({key:dict(native,Price=1)}),terms,now,day)


class LaVictoriaAdapterTest(unittest.TestCase):
    def test_tax_inclusive_offer_and_fail_closed(self):
        from .adapters.ec_la_victoria import EcLaVictoriaAdapter, PDP, IMAGE, NAME, SKU, LOCATION
        a = EcLaVictoriaAdapter()
        price = '<span>Original price was: &#36;9,99.</span><span>Current price is: &#36;4,99.</span>'
        listing = f'<div class="porto-tb-item product post-99332 sale instock purchasable product-type-simple"><a href="{PDP}">{NAME}</a><a data-product_id="99332" data-product_sku="{SKU}">{price}</a></div><div class="porto-tb-item product post-123">'
        s = dict(price="4.34", priceCurrency="USD", valueAddedTaxIncluded="false")
        o = dict(price="4.34", priceCurrency="USD", availability="http://schema.org/InStock", url=PDP,
                 seller={"name":"LA VICTORIA"}, priceSpecification=s, priceValidUntil="2028-12-31")
        product = {"@type":"Product","@id":PDP+"#richSnippet","name":NAME+" - La Victoria - Ecuador",
                   "sku":SKU,"image":[{"url":IMAGE}],"brand":{"name":"WANBO"},"offers":o}
        detail = f'<h1 class="page-title">{NAME}</h1><div class="single-product-price"><p class="price">{price}</p></div><script type="application/ld+json">'+json.dumps({"@graph":[product]})+'</script>'
        p = dict(id=99332,sku=SKU,name=NAME,permalink=PDP,type="simple",on_sale=True,is_in_stock=True,is_purchasable=True,
                 images=[dict(id=99333,src=IMAGE)],prices=dict(currency_code="USD",currency_minor_unit=2,price_range=None,price="499",sale_price="499",regular_price="999"))
        terms = "incluyen IVA; a nivel nacional, a través de las empresas de courier Servientrega o Laar Courier"
        observed = "2027-01-01T07:30:00Z"
        result = a.parse(listing,detail,p,terms,observed)
        self.assertEqual((result.normal_price,result.promo_price,result.locations,result.barcode),("9.99","4.99",[LOCATION],SKU))
        self.assertIsNone(result.valid_until)
        self.assertIsNone(a.parse(listing,detail,dict(p,is_in_stock=False),terms,observed))
        self.assertIsNone(a.parse("",detail,p,terms,observed))
        for l,d,data,t in [(listing.replace("4,99","4,89"),detail,p,terms),
                           (listing,detail.replace("4,99","4,89"),p,terms),
                           (listing,detail.replace('"valueAddedTaxIncluded": "false"','"valueAddedTaxIncluded": true'),p,terms),
                           (listing,detail,dict(p,images=[dict(id=99333,src=PDP)]),terms),
                           (listing,detail,p,"unknown delivery")]:
            with self.assertRaises(ValueError):
                a.parse(l,d,data,t,observed)


class DadalalaAdapterTest(unittest.TestCase):
    def test_verified_price_and_fail_closed(self):
        from .adapters.id_dadalala import IdDadalalaAdapter,PDP,IMAGE,THUMB,CART_THUMB,NAME,SKU,LOCATION
        a = IdDadalalaAdapter()
        form = '<form action="'+PDP+'">'+''.join(f'<input name="{k}" value="{v}">' for k,v in (
            ("my-item-id","493/-/"),("my-item-name",NAME),("my-item-url",PDP),("my-item-price","98900"),("my-item-thumb",CART_THUMB)))+'<button name="my-add-button"></button></form>'
        listing = f'<div class="gridpad"><a href="{PDP}" rel="bookmark" title="{NAME}"><img src="{THUMB}"></a><div class="disclabel"></div><span class="hargathumb">Rp 98.900</span><span class="coret small">Rp 148.900</span><div class="small stock_kode"><font>Tersedia</font> / {SKU}</div>{form}<div class="gridpad">'
        detail = f'<meta property="og:image" content="{IMAGE}"><div class="boxdetail"><h1>{NAME}</h1><span class="harga">Rp 98.900</span><span class="coret">Rp 148.900</span><table><tr><td>Kode</td><td>{SKU}</td></tr><tr><td>Stok</td><td><font>Tersedia</font> (1000)</td></tr></table>{form}<img src="{IMAGE}" alt="Hampers Dresanala Paket A">REGULER: J&amp;T, JNE, SiCepat CARGO: JNE JTR, J&amp;T Cargo'
        delivery = "seluruh kota/kabupaten yang dapat dijangkau oleh jasa ekspedisi"
        observed = "2027-01-01T08:30:00Z"
        o = a.parse(listing,detail,delivery,observed)
        self.assertEqual((o.normal_price,o.promo_price,o.locations),("148900","98900",[LOCATION]))
        self.assertIsNone(o.valid_until)
        self.assertIsNone(a.parse("",detail,delivery,observed))
        self.assertIsNone(a.parse(listing,detail.replace("(1000)","(0)"),delivery,observed))
        self.assertIsNone(a.parse(listing.replace("class=\"disclabel\"","class=\"regular\""),detail,delivery,observed))
        for l,d,t in [(listing.replace("98900","99900"),detail,delivery),
                      (listing,detail.replace("Rp 98.900","Rp 99.900"),delivery),
                      (listing,detail.replace(IMAGE,PDP),delivery),
                      (listing.replace(SKU,"123"),detail,delivery),
                      (listing,detail,"unknown delivery")]:
            with self.assertRaises(ValueError):
                a.parse(l,d,t,observed)

class NakiStoreAdapterTests(unittest.TestCase):
    def fixture(self, ident):
        from .adapters.in_naki_store import BASE, REVIEWED, image_url
        slug,pid,vid,title,sku,filename,_ = REVIEWED[ident]
        url = BASE + "/product-page/" + slug
        image = image_url(filename)
        v = dict(id=vid, sku=sku, isVisible=True, optionsSelections=[],
                 availableForPreOrder=False, subscriptionPlans={"list":[]},
                 automaticDiscount=None, surcharge=0, inventory={"status":"in_stock"},
                 price=200, comparePrice=149, hasDiscount=True)
        p = dict(id=pid, name=title, sku=sku, urlPart=slug, currency="INR",
                 isVisible=True, productType="physical", options=[], customTextFields=[],
                 itemDiscount=None, subscriptionPlans={"list":[],"oneTimePurchase":None},
                 productItems=[v], media=[{"fullUrl":image,"mediaType":"PHOTO"}],
                 isInStock=True, inventory={"status":"in_stock"},
                 price=200, discountedPrice=149, comparePrice=149)
        doc = {"@type":"Product","name":title,"sku":sku,"image":[{"contentUrl":image}],
               "offers":{"@type":"Offer","url":url,"priceCurrency":"INR","price":"149",
                         "availability":"https://schema.org/InStock",
                         "seller":{"@type":"Organization","name":"Naki Store","sameAs":BASE}}}
        listing = f'<a href="{url}">{title} Regular Price ₹200.00 Sale Price ₹149.00</a>'
        return slug,p,doc,listing

    def page(self,slug,p,doc):
        from .adapters.in_naki_store import APP_ID
        data = {"appsWarmupData":{APP_ID:{slug:{"product":p,"absoluteProductUrl":doc["offers"]["url"]}}}}
        return ('<script type="application/json" id="wix-warmup-data">'+json.dumps(data)+'</script>'
                '<script type="application/ld+json">'+json.dumps(doc)+'</script>')

    def test_current_receipts_and_fail_closed(self):
        from .adapters.in_naki_store import InNakiStoreAdapter, REVIEWED, LOCATION
        a=InNakiStoreAdapter()
        stamp="2027-01-01T13:00:00Z"
        for ident in REVIEWED:
            slug,p,d,listing=self.fixture(ident)
            row=a.parse(listing,self.page(slug,p,d),ident,stamp)
            self.assertEqual((row.id,row.normal_price,row.promo_price,row.locations,row.observed_at),
                             (ident,"200","149",[LOCATION],stamp))
            self.assertIsNone(row.valid_until)
            for key,val in [("currency","USD"),("productItems",[]),("isInStock",False),
                            ("media",[]),("comparePrice",148),("options",["variant"]),
                            ("itemDiscount",{"label":"member only"})]:
                with self.subTest(ident=ident,key=key), self.assertRaises(ValueError):
                    a.parse(listing,self.page(slug,dict(p,**{key:val}),d),ident,stamp)
            badv=dict(p["productItems"][0],subscriptionPlans={"list":[{"id":"subscription"}]})
            with self.assertRaises(ValueError):
                a.parse(listing,self.page(slug,dict(p,productItems=[badv]),d),ident,stamp)
            for key,val in [("availability","https://schema.org/OutOfStock"),("price","148"),("priceCurrency","USD")]:
                bad= dict(d,offers=dict(d["offers"],**{key:val}))
                with self.assertRaises(ValueError):
                    a.parse(listing,self.page(slug,p,bad),ident,stamp)
            with self.assertRaises(ValueError):
                a.parse(listing.replace("149.00","148.00"),self.page(slug,p,d),ident,stamp)
            self.assertIsNone(a.parse("",self.page(slug,p,d),ident,stamp))
            full= dict(p,discountedPrice=200,comparePrice=200,
                       productItems=[dict(p["productItems"][0],comparePrice=200,hasDiscount=False)])
            self.assertIsNone(a.parse(listing,self.page(slug,full,dict(d,offers=dict(d["offers"],price="200"))),ident,stamp))

    def test_policy_must_confirm_scope_and_full_payment(self):
        from .adapters.in_naki_store import InNakiStoreAdapter
        p=("We currently ship to addresses across India. "
           "Your order will be processed only after we receive full payment. "
           "The applicable shipping fee will be displayed at checkout")
        InNakiStoreAdapter.validate_policy(p)
        for phrase in ("across India","full payment","shipping fee"):
            with self.assertRaises(ValueError):
                InNakiStoreAdapter.validate_policy(p.replace(phrase,"changed"))


class ElectrojetAdapterTests(unittest.TestCase):
    def test_reviewed_cash_offers_and_fail_closed(self):
        from .adapters.py_electrojet import PyElectrojetAdapter, REVIEWED, BASE, IMAGE_BASE
        a = PyElectrojetAdapter()
        for sku, (slug, title, ext, _, _, _) in REVIEWED.items():
            path = "/producto/" + slug
            listing = ('<h1>¡Aprovechá las superofertas de <span>Enero<!-- -->!</span></h1>'
                       f'<a class="block h-full" href="{path}"><p>{title}</p>'
                       '<div aria-selected="true">Al contado</div>'
                       '<p class="line-through">Gs. <!-- -->399.000</p>'
                       '<span class="font-bold text-primary-blue block">Gs. <!-- -->363.000</span>'
                       '<p>Te ahorrás Gs. <!-- -->36.000</p></a>')
            o = {"@type": "Offer", "url": BASE + path, "priceCurrency": "PYG", "price": 363000,
                 "availability": "https://schema.org/InStock", "itemCondition": "https://schema.org/NewCondition"}
            p = {"@type": "Product", "sku": sku, "name": title,
                 "image": IMAGE_BASE + sku + "/fotos/" + slug + "." + ext, "offers": o}
            def page(obj):
                return ('<script type="application/ld+json">' + json.dumps(obj) + '</script>'
                        '<span>Disponible</span><p>Precio contado</p></div><div class="flex items-baseline gap-3">'
                        '<span class="current">Gs. <!-- -->363.000</span>'
                        '<span class="line-through">Gs. <!-- -->399.000</span>')
            loc = [{"type": "country", "country_code": "PY", "country": "Paraguay"}]
            stamp = "2027-01-01T16:40:00Z"
            offer = a.parse(listing, page(p), sku, loc, stamp)
            self.assertEqual((offer.normal_price, offer.promo_price), ("399000", "363000"))
            self.assertEqual(offer.currency, "PYG")
            self.assertIsNone(offer.valid_until)
            self.assertIsNone(a.parse(listing, page(dict(p, offers=dict(o, availability="https://schema.org/OutOfStock"))), sku, loc, stamp))
            for bad_listing, bad_page in [(listing.replace('Al contado', 'En cuotas'), page(p)),
                    (listing.replace('36.000','35.000'), page(p)),
                    (listing.replace('Enero','Diciembre'), page(p)),
                    (listing, page(dict(p, offers=dict(o, price=362000)))),
                    (listing, page(p).replace('399.000','400.000'))]:
                with self.assertRaises(ValueError):
                    a.parse(bad_listing, bad_page, sku, loc, stamp)
            self.assertIsNone(a.parse(listing.split('<a')[0], page(p), sku, loc, stamp))


class ContinenteAdapterTests(unittest.TestCase):
    def test_local_price_date_and_image_proof(self):
        from datetime import date
        from .adapters.pt_continente import BASE, candidates, parse_offer
        sku = "7736871"
        url = BASE + "/produto/convetor-eletrico-portatil-2000w-bazarao-" + sku + ".html"
        image = BASE + "/dw/image/v2/BDVS_PRD/on/demandware.static/-/Sites-col-master-catalog/default/dw652ab4e0/images/col/773/" + sku + "-cima.jpg?sw=280&sh=280"
        listing = '<a href="' + url + '"><img src="' + image.replace("&", "&amp;") + '"></a>'
        self.assertEqual(list(candidates(listing)), [(url, sku, image)])
        self.assertEqual(list(candidates(listing.replace('7736871-cima','7736872-cima'))), [])
        product = dict(**{"@type":"Product"},sku=sku,mpn=sku,name="Convetor Elétrico Portátil 2000W Bazarão",brand={"name":"Bazarão"},
          itemCondition="https://schema.org/NewCondition",image=[image.split("?")[0]+"?sw=2000&sh=2000"],
          offers={"@type":"Offer","url":url,"priceCurrency":"EUR","price":"7.49","priceValidUntil":"2027-01-11","availability":"https://schema.org/InStock"})
        page = '<button data-method-selected="home" data-default-channel="col_1500-392" data-home-value="1500-392 Lisboa"></button>'
        page += '<script type="application/ld+json">'+json.dumps(product)+'</script>'
        page += 'Promoção válida de 29/12/2026 a 11/01/2027'
        page += '<span class="strike-through pwc-tile--price-dashed"><span class="value pwc-tile--price-value" content="7.49">14,99&euro;</span></span><span class="pwc-tile--price-primary">7<span class="decimalPrice">,49&euro;</span></span>'
        args = (url,sku,image,date(2027,1,2),"2027-01-02T12:00:00Z")
        offer = parse_offer(page,*args)
        self.assertEqual((offer.normal_price,offer.promo_price,offer.valid_until),("14.99","7.49","2027-01-11"))
        self.assertEqual(offer.locations[0]["city"],"Lisbon")
        for bad in [page.replace("col_1500-392","col_1000-100"),page.replace('"price": "7.49"','"price": "9.99"'),
                    page.replace("cima.jpg?sw=2000","outro.jpg?sw=2000"),page.replace('"priceCurrency": "EUR"','"priceCurrency": "USD"')]:
            with self.assertRaises(ValueError):
                parse_offer(bad,*args)
        self.assertIsNone(parse_offer(page.replace("InStock","OutOfStock"),*args))
        self.assertIsNone(parse_offer(page.replace("14,99","7,50"),*args))
        self.assertIsNone(parse_offer(page,url,sku,image,date(2027,1,12),args[-1]))

    def test_existing_valid_rows_preserved_without_refresh(self):
        from datetime import date
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from .adapters.pt_continente import PtContinenteAdapter, BASE, LOCATIONS
        from .models import CrawledOffer
        a = PtContinenteAdapter()
        old = CrawledOffer(id="continente-pt-1234567",catalog_id=a.catalog_id,retailer=a.retailer,country="PT",
          product_name="Existing reviewed offer",normal_price="5",promo_price="4",currency="EUR",
          image_url=BASE+"/example.jpg",source_url=BASE+"/example.html",observed_at="2026-12-29T12:00:00Z",
          locations=LOCATIONS,valid_from="2026-12-29",valid_until="2027-01-10")
        new = CrawledOffer(**{**old.__dict__,"id":"continente-pt-7654321","observed_at":"2027-01-02T12:00:00Z"})
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            g=root/"pretio/promos/highlights/global"
            g.mkdir(parents=True)
            (g/"PT.json").write_text(json.dumps({"items":[old.to_v2_dict()]}))
            (root/"pretio/promos/catalog_app.json").write_text(json.dumps({"items":[{"id":a.catalog_id,"url":BASE+"/folhetos/","locations":[{"type":"country","country_code":"PT","country":"Portugal"}]}]}))
            with patch("tooling.pretio_crawler.adapters.pt_continente._get",return_value="fixture"), patch("tooling.pretio_crawler.adapters.pt_continente.candidates",return_value=[("url","7654321","image")]), patch("tooling.pretio_crawler.adapters.pt_continente.sleep"), patch("tooling.pretio_crawler.adapters.pt_continente.parse_offer",return_value=new), patch("tooling.pretio_crawler.adapters.pt_continente._image_live",return_value=True):
                self.assertEqual(a.fetch(root,date(2027,1,2)),[old,new])


class FurnitureDirectAdapterTests(unittest.TestCase):
    def test_clearance_prices_identity_and_delivery(self):
        from .adapters.my_furniture_direct import MyFurnitureDirectAdapter, BASE, REVIEWED, REGIONS
        a = MyFurnitureDirectAdapter()
        for ident,(slug,sku,name,brand,filename,label) in REVIEWED.items():
            pdp=BASE+"/product/"+slug+"/"
            image=BASE+"/wp-content/uploads/2026/10/"+filename
            prices='<del aria-hidden="true"><bdi>RM&nbsp;132.00</bdi></del><ins aria-hidden="true"><bdi>RM&nbsp;65.00</bdi></ins>'
            listing=f'<div class="wd-product wd-col instock sale purchasable product-type-simple product_cat-stock-clearance" data-id="{ident}"><a href="{pdp}" data-product_sku="{sku}"></a><span class="price">{prices}</span></div>'
            offer={"url":pdp,"seller":{"@id":BASE+"/#organization"},"availability":"https://schema.org/InStock",
                "priceSpecification":[{"@type":"UnitPriceSpecification","price":"65.00","priceCurrency":"MYR"},
                    {"@type":"UnitPriceSpecification","price":"132.00","priceCurrency":"MYR","priceType":"https://schema.org/ListPrice"}],
                "shippingDetails":[{"shippingDestination":[{"@type":"DefinedRegion","addressCountry":"MY","addressRegion":region}]} for region in sorted(REGIONS)]}
            product={"@type":"Product","name":name,"sku":sku,"url":pdp,"brand":{"name":brand},"image":{"@id":pdp+"#primaryimage"},"offers":[offer]}
            def page(obj):
                return '<script type="application/ld+json">'+json.dumps({"@graph":[obj,{"@id":pdp+"#primaryimage","url":image,"contentUrl":image}]})+'</script>'+f'<p class="price">{prices}</p><p class="stock in-stock">2 in stock</p><button type="submit" name="add-to-cart" value="{ident}" class="single_add_to_cart_button button alt">Add to cart</button>'
            loc=[{"type":"province","country_code":"MY","country":"Malaysia","province":"Selangor","province_code":"geonames:1733037"}]
            args=(ident,loc,"2027-01-02T14:00:00Z")
            row=a.parse(listing,page(product),*args)
            self.assertEqual((row.id,row.normal_price,row.promo_price,row.locations,row.product_name),("obs24-furniture-direct-my-"+ident,"132.00","65.00",loc,label))
            self.assertFalse(row.is_countrywide)
            self.assertIsNone(a.parse("",page(product),*args))
            self.assertIsNone(a.parse(listing,page(product).replace("2 in stock","0 in stock"),*args))
            for bad in [dict(offer, shippingDetails=offer["shippingDetails"][:-1]),dict(offer,seller={"@id":"https://other.example"}),dict(offer,priceSpecification=[offer["priceSpecification"][0],dict(offer["priceSpecification"][1],priceType="MSRP")]),dict(offer,priceSpecification=[dict(offer["priceSpecification"][0],price="66.00"),offer["priceSpecification"][1]])]:
                with self.assertRaises(ValueError):
                    a.parse(listing,page(dict(product,offers=[bad])),*args)
            with self.assertRaises(ValueError):
                a.parse(listing,page(product).replace("RM&nbsp;65.00","RM&nbsp;66.00"),*args)


class ArumahAdapterTests(unittest.TestCase):
    def test_single_coffee_table_variant_and_visible_prices(self):
        from .adapters.id_arumah import IdArumahAdapter,BASE,PDP,IMAGE,NAME,ITEM
        a=IdArumahAdapter()
        price='<del aria-hidden="true"><bdi>Rp3.290.000</bdi></del><ins aria-hidden="true"><bdi>Rp1.974.000</bdi></ins>'
        listing=f'<li class="product post-11282 instock sale purchasable product-type-variable"><a href="{PDP}"><img src="{IMAGE}">{NAME}</a><span class="price">{price}</span></li>'
        v={"variation_id":11297,"sku":"AFC 3001","attributes":{"attribute_type":"Coffe Table"},"image_id":11287,
           "is_in_stock":True,"is_purchasable":True,"variation_is_active":True,"variation_is_visible":True,
           "backorders_allowed":False,"display_regular_price":3290000,"display_price":1974000}
        offer={"url":PDP,"priceCurrency":"IDR","price":"1974000","seller":{"name":"A RUMAH Furniture","url":BASE},
           "availability":"https://schema.org/InStock","priceSpecification":[{"@type":"UnitPriceSpecification","priceCurrency":"IDR","price":"1974000"}]}
        p={"@type":"Product","name":NAME,"url":PDP,"sku":11282,"image":IMAGE,"offers":[offer]}
        def page(obj=p,variations=None):
            if variations is None: variations=[v]
            return ('<script type="application/ld+json">'+json.dumps({"@graph":[obj]})+'</script>'
                    f'<form class="variations_form cart" action="{PDP}" data-product_id="11282" data-product_variations=\'{json.dumps(variations)}\'>'
                    f'<div class="price arumah-price-card">{price}</div><div class="arumah-shipping-row"><span>Pengiriman</span><div><b>Indonesia</b></div></div>')
        loc=[{"type":"country","country_code":"ID","country":"Indonesia"}]
        args=(loc,"2027-01-02T15:28:00Z")
        row=a.parse(listing,page(),*args)
        self.assertEqual((row.id,row.normal_price,row.promo_price,row.variant,row.locations),(ITEM,"3290000","1974000","Coffee Table",loc))
        self.assertIsNone(row.valid_until)
        self.assertIsNone(a.parse("",page(),*args))
        self.assertIsNone(a.parse(listing,page(variations=[dict(v,is_in_stock=False)]),*args))
        for detail in [page(variations=[dict(v,sku="wrong")]),page(variations=[dict(v,display_regular_price=3300000)]),page(variations=[v,v]),page(dict(p,image="https://other.example/img.jpg")),page(dict(p,offers=[dict(offer,price="1975000")])),page().replace("<b>Indonesia</b>","<b>Other</b>"),page().replace("Rp1.974.000","Rp1.975.000")]:
            with self.assertRaises(ValueError):
                a.parse(listing,detail,*args)


class BiolineAdapterTests(unittest.TestCase):
    def test_reviewed_sale_dates_and_source_identity(self):
        from datetime import date
        from .adapters.rs_bioline import RsBiolineAdapter,BASE,REVIEWED
        a=RsBiolineAdapter()
        for sku,(ident,slug,name,filename,brand,size) in REVIEWED.items():
            pdp=BASE+"/p/"+slug+"/"; image=BASE+"/wp-content/uploads/"+filename
            price='<del aria-hidden="true"><bdi>250,00&nbsp;rsd</bdi></del><ins aria-hidden="true"><bdi>229,99&nbsp;rsd</bdi></ins>'
            listing=f'<div class="product-grid-item instock sale purchasable product-type-simple product_cat-zdrava-hrana-akcija" data-id="{ident}"><a href="{pdp}" data-product_sku="{sku}">{name}</a><span class="price">{price}</span></div>'
            o={"url":pdp,"priceCurrency":"RSD","price":"229.99","seller":{"name":"Bioline","url":BASE},
                "availability":"https://schema.org/InStock","priceValidUntil":"2027-01-06",
                "priceSpecification":[{"@type":"UnitPriceSpecification","priceCurrency":"RSD","price":"229.99","validThrough":"2027-01-06"},
                    {"@type":"UnitPriceSpecification","priceCurrency":"RSD","price":"250.00","priceType":"https://schema.org/ListPrice"}]}
            p={"@type":"Product","name":name,"url":pdp,"sku":sku,"image":image,"brand":{"name":brand},"offers":[o]}
            def page(obj):
                return '<script type="application/ld+json">'+json.dumps({"@graph":[obj]})+'</script>'+f'<p class="price">{price}</p><button type="submit" name="add-to-cart" value="{ident}" class="single_add_to_cart_button button alt">Dodaj u korpu</button>'
            loc=[{"type":"country","country_code":"RS","country":"Serbia"}]
            args=(sku,loc,date(2027,1,2),"2027-01-02T16:30:00Z")
            row=a.parse(listing,page(p),*args)
            self.assertEqual((row.id,row.normal_price,row.promo_price,row.valid_until,row.locations),("bioline-rs-"+sku,"250.00","229.99","2027-01-06",loc))
            self.assertIsNone(a.parse("",page(p),*args))
            self.assertIsNone(a.parse(listing,page(p),sku,loc,date(2027,1,7),args[-1]))
            self.assertIsNone(a.parse(listing,page(dict(p,offers=[dict(o,availability="https://schema.org/OutOfStock")])),*args))
            for bad in [dict(o,priceValidUntil="2027-01-07"),dict(o,price="229.98"),dict(o,priceSpecification=[o["priceSpecification"][0],dict(o["priceSpecification"][1],priceType="MSRP")]),dict(o,seller={"name":"Other","url":BASE})]:
                with self.assertRaises(ValueError):
                    a.parse(listing,page(dict(p,offers=[bad])),*args)
            with self.assertRaises(ValueError):
                a.parse(listing,page(dict(p,image="https://other.example/photo.jpg")),*args)

    def test_missing_listing_preserves_dated_prior_without_refresh(self):
        from datetime import date
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from .adapters.rs_bioline import RsBiolineAdapter,LISTING
        from .models import CrawledOffer
        a=RsBiolineAdapter()
        loc=[{"type":"country","country_code":"RS","country":"Serbia"}]
        prior=CrawledOffer(id="bioline-rs-9138",catalog_id=a.catalog_id,retailer=a.retailer,country="RS",product_name="Review",normal_price="5",promo_price="4",currency="RSD",image_url="https://bioline.rs/example.webp",source_url="https://bioline.rs/p/example/",observed_at="2027-01-01T12:00:00Z",valid_until="2027-01-03",locations=loc)
        with TemporaryDirectory() as tmp:
            root=Path(tmp); g=root/"pretio/promos/highlights/global"; g.mkdir(parents=True)
            (g/"RS.json").write_text(json.dumps({"items":[prior.to_v2_dict()]}))
            (root/"pretio/promos/catalog_app.json").write_text(json.dumps({"items":[{"id":a.catalog_id,"url":LISTING,"locations":loc}]}))
            with patch("tooling.pretio_crawler.adapters.rs_bioline.canonical_country_location",return_value=loc),patch("tooling.pretio_crawler.adapters.rs_bioline._get",return_value="pouzdanu dostavu širom zemlje"),patch("tooling.pretio_crawler.adapters.rs_bioline.sleep"):
                self.assertEqual(a.fetch(root,date(2027,1,2)),[prior])
                self.assertEqual(a.fetch(root,date(2027,1,4)),[])
