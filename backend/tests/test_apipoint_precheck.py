import unittest
from unittest.mock import patch

try:
    from backend.providers.apipoint import ApiPointProvider
except ImportError:
    from providers.apipoint import ApiPointProvider


class ApiPointPrecheckTests(unittest.TestCase):
    def test_precheck_sends_documented_source_and_plate_parameter(self):
        provider = ApiPointProvider()
        provider.api_key = "test-token"
        response = {
            "status": 200,
            "price": "2.10",
            "result": {
                "reportnewcheck": {
                    "error": False,
                    "result": {"vin": "XWEFU411BD0004878"},
                }
            },
        }
        with patch.object(provider, "_call", return_value=response) as call:
            result = provider.get_precheck(plate="С060ЕО777")

        call.assert_called_once_with({
            "sources": "reportnewcheck",
            "gosnumber": "С060ЕО777",
        })
        self.assertEqual(result["vin"], "XWEFU411BD0004878")
        self.assertEqual(result["price"], "2.10")

    def test_precheck_sends_vin(self):
        provider = ApiPointProvider()
        provider.api_key = "test-token"
        response = {
            "status": 200,
            "price": "2.10",
            "result": {
                "reportnewcheck": {
                    "error": False,
                    "result": {"vin": "Y4K8844WXKB001247"},
                }
            },
        }
        with patch.object(provider, "_call", return_value=response) as call:
            provider.get_precheck(vin="Y4K8844WXKB001247")

        call.assert_called_once_with({
            "sources": "reportnewcheck",
            "vin": "Y4K8844WXKB001247",
        })


if __name__ == "__main__":
    unittest.main()
