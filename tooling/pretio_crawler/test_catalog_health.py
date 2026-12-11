import unittest
import urllib.error
from unittest import mock

from tooling.pretio_crawler import catalog_health


class _Resp:
    def __init__(self, url, status=200):
        self.status = status
        self._url = url

    def geturl(self):
        return self._url

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


ITEM = {
    "id": "example-location-live",
    "merchant": "Example",
    "url": "https://www.example.co.id/promosi",
    "locations": [{"country_code": "ID"}],
}


def _http_error(req, code):
    return urllib.error.HTTPError(req.full_url, code, "err", {}, None)


class CatalogHealthMethodTests(unittest.TestCase):
    def test_head_404_falls_back_to_get(self):
        # Some retailer sites only route GET and answer 404 to HEAD.
        methods = []

        def fake_urlopen(req, timeout):
            methods.append(req.get_method())
            if req.get_method() == "HEAD":
                raise _http_error(req, 404)
            return _Resp(req.full_url)

        with mock.patch.object(catalog_health.urllib.request, "urlopen", fake_urlopen):
            result = catalog_health._check_one(ITEM, "2026-12-11", 10)
        self.assertEqual(methods, ["HEAD", "GET"])
        self.assertEqual(result["health"], "ok")
        self.assertEqual(result["status"], 200)

    def test_get_404_is_still_an_error(self):
        def fake_urlopen(req, timeout):
            raise _http_error(req, 404)

        with mock.patch.object(catalog_health.urllib.request, "urlopen", fake_urlopen):
            result = catalog_health._check_one(ITEM, "2026-12-11", 10)
        self.assertEqual(result["health"], "error")
        self.assertEqual(result["status"], 404)


if __name__ == "__main__":
    unittest.main()
