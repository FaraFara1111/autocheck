import json
import unittest
from unittest.mock import patch

try:
    from backend.providers import apipoint as apipoint_module
    from backend.providers.apipoint import ApiPointProvider
    from backend.providers.base import ProviderError
except ImportError:
    from providers import apipoint as apipoint_module
    from providers.apipoint import ApiPointProvider
    from providers.base import ProviderError


VIN = "JMBSTCY4A8U004663"
RESULT_URL = "https://apipoint.ru/trk/dt/api.ashx?key=test-key&vin=" + VIN


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self):
        return self.payload.encode("utf-8")


class ApiPointFullApiResultTests(unittest.TestCase):
    def setUp(self):
        self.provider = ApiPointProvider()
        self.provider.api_key = "test-key"

    def test_fetches_completed_report_from_result_url(self):
        initial = {
            "status": 200,
            "result": {
                "fullapi": {
                    "error": False,
                    "result": {"vin": VIN, "status": 1, "url": RESULT_URL},
                }
            },
        }
        completed = {
            "error": False,
            "vin": VIN,
            "result": {
                "vininfo": {
                    "reghistory": {
                        "marka": "MITSUBISHI",
                        "markaModel": "MITSUBISHI LANCER",
                        "vehicle_releaseyear": "2008",
                    }
                },
                "status": 4,
            },
        }
        with patch.object(
            self.provider,
            "_call",
            return_value=initial,
        ), patch.object(apipoint_module, "urlopen", return_value=FakeResponse(json.dumps(completed))) as fetch:
            report = self.provider.get_report(vin=VIN)

        self.assertEqual(report["report"]["fullapi"]["result"]["vininfo"]["reghistory"]["marka"], "MITSUBISHI")
        fetch.assert_called_once()
        self.assertEqual(fetch.call_args.args[0].full_url, RESULT_URL)

    def test_rejects_result_url_outside_apipoint(self):
        initial = {
            "result": {
                "fullapi": {
                    "error": False,
                    "result": {
                        "vin": VIN,
                        "status": 1,
                        "url": "https://example.com/result.json",
                    },
                }
            }
        }
        with patch.object(self.provider, "_call", return_value=initial):
            with self.assertRaises(ProviderError):
                self.provider.get_report(vin=VIN)


if __name__ == "__main__":
    unittest.main()
