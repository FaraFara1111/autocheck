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
        def source_response(source, price, payload):
            return {"status": 200, "price": price, "result": {source: payload}}

        with patch.object(self.provider, "_call", side_effect=[
            response,
            source_response("probeg2", "2.10", {"error": False, "result": [{"Probeg": 180000, "DateString": "11.08.2017", "SourceName": "из техосмотра"}]}),
            source_response("offerbyvin", "1.80", {"error": False, "result": {"offerList": [{"Distance": 190000, "Credate": "2020-05-01", "Url": "https://example.test/car"}]}}),
        ]) as call:
            result = self.provider.get_report(vin="Y4K8844WXKB001247")

        self.assertEqual(call.call_args_list[0].args[0], {
            "sources": "fullapi",
            "vin": "Y4K8844WXKB001247",
        })
        self.assertEqual(call.call_args_list[1].args[0], {"sources": "probeg2", "vin": "Y4K8844WXKB001247"})
        self.assertEqual(call.call_args_list[2].args[0], {"sources": "offerbyvin", "vin": "Y4K8844WXKB001247"})
        self.assertEqual(result["price"], "28.90")
        self.assertIn("probeg2", result["report"]["fullapi"]["result"]["vininfo"])
        self.assertIn("offerbyvin", result["report"]["fullapi"]["result"]["vininfo"])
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
        self.assertEqual(call.call_args_list[0].args[0], {"sources": "fullapi", "vin": "Y4K8844WXKB001247"})
        self.assertEqual(result["plate"], "А123АА777")

    def test_normalizes_latin_keyboard_plate_to_cyrillic(self):
        with patch.object(self.provider, "_call", return_value={
            "status": 200,
            "result": {"reportnewcheck": {"error": False, "result": {"vin": "Y4K8844WXKB001247"}}},
        }) as call:
            self.provider.get_precheck(plate="A123AA777")
        call.assert_called_once_with({"sources": "reportnewcheck", "gosnumber": "А123АА777"})

    def test_accepts_number2vin_success_without_explicit_error_flag(self):
        with patch.object(self.provider, "_call", return_value={
            "status": 200,
            "result": {"number2vin": {"result": {"vin": "Y4K8844WXKB001247"}}},
        }):
            self.assertEqual(self.provider._resolve_vin("А123АА777"), "Y4K8844WXKB001247")


if __name__ == "__main__":
    unittest.main()
