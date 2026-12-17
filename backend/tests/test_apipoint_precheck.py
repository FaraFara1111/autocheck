import unittest
from unittest.mock import patch

try:
    from backend.providers.apipoint import ApiPointProvider
except ImportError:
    from providers.apipoint import ApiPointProvider


class ApiPointPrecheckTests(unittest.TestCase):
    def test_provider_timeouts_are_bounded_and_invalid_values_use_defaults(self):
        with patch.dict("os.environ", {
            "APIPOINT_TIMEOUT_SECONDS": "999999",
            "APIPOINT_REPORT_MAX_WAIT_SECONDS": "999999",
            "APIPOINT_POLL_INTERVAL_SECONDS": "1",
        }):
            provider = ApiPointProvider()
        self.assertEqual(provider.timeout, 30)
        self.assertEqual(provider.max_wait_seconds, 600)
        self.assertEqual(provider.poll_interval_seconds, 5)

        with patch.dict("os.environ", {
            "APIPOINT_TIMEOUT_SECONDS": "not-a-number",
            "APIPOINT_REPORT_MAX_WAIT_SECONDS": "broken",
            "APIPOINT_POLL_INTERVAL_SECONDS": "broken",
        }):
            provider = ApiPointProvider()
        self.assertEqual(provider.timeout, 30)
        self.assertEqual(provider.max_wait_seconds, 300)
        self.assertEqual(provider.poll_interval_seconds, 10)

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
