import unittest
from unittest.mock import patch

try:
    from backend.providers.apipoint import ApiPointProvider
    from backend.providers.base import ProviderError
except ImportError:
    from providers.apipoint import ApiPointProvider
    from providers.base import ProviderError


class ApiPointFullApiTests(unittest.TestCase):
    def setUp(self):
        self.provider = ApiPointProvider()
        self.provider.api_key = "test-token"

    def test_requests_fullapi_and_returns_aggregate_payload(self):
        response = {
            "status": 200,
            "price": "25.00",
            "result": {
                "fullapi": {
                    "error": False,
                    "result": {
                        "status": 4,
                        "vininfo": {
                            "reghistory": {"marka": "FORD", "markaModel": "FOCUS"},
                            "dtp": {"hasDtp": True, "accident": [{"type": "Столкновение"}]},
                        },
                    },
                },
            },
        }
        with patch.object(self.provider, "_call", return_value=response) as call:
            result = self.provider.get_report(vin="Y4K8844WXKB001247")

        call.assert_called_once_with({
            "sources": "fullapi",
            "vin": "Y4K8844WXKB001247",
        })
        self.assertEqual(result["price"], "25.00")
        self.assertEqual(result["report"]["fullapi"]["result"]["status"], 4)
        self.assertEqual(result["vin"], "Y4K8844WXKB001247")

    def test_rejects_fullapi_response_without_vininfo(self):
        response = {
            "status": 200,
            "result": {"fullapi": {"error": False, "result": {"status": 4}}},
        }
        with patch.object(self.provider, "_call", return_value=response):
            with self.assertRaises(ProviderError):
                self.provider.get_report(vin="Y4K8844WXKB001247")

    def test_resolves_plate_before_requesting_fullapi(self):
        response = {
            "status": 200,
            "price": "25.00",
            "result": {
                "fullapi": {
                    "error": False,
                    "result": {"status": 4, "vininfo": {"reghistory": {"marka": "FORD"}}},
                },
            },
        }
        with patch.object(self.provider, "_resolve_vin", return_value="Y4K8844WXKB001247") as resolve:
            with patch.object(self.provider, "_call", return_value=response) as call:
                result = self.provider.get_report(plate="А123АА777")

        resolve.assert_called_once_with("А123АА777")
        call.assert_called_once_with({"sources": "fullapi", "vin": "Y4K8844WXKB001247"})
        self.assertEqual(result["plate"], "А123АА777")


if __name__ == "__main__":
    unittest.main()
