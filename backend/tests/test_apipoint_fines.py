import unittest
from unittest.mock import patch

from backend.providers.apipoint import ApiPointProvider


class ApiPointFinesTests(unittest.TestCase):
    def setUp(self):
        self.provider = ApiPointProvider()
        self.provider.api_key = "test-token"

    def test_optional_fines_resolve_sts_from_plate_and_include_cost(self):
        with patch.object(self.provider, "_call", side_effect=[
            {
                "status": 200,
                "price": "2.00",
                "result": {
                    "number2sts": {
                        "error": False,
                        "result": {"sts": "74СР111477(AGI0619097)"},
                    }
                },
            },
            {
                "status": 200,
                "price": "1.30",
                "result": {
                    "gosuslugifineinfo": {
                        "error": False,
                        "result": {"items": [{"BillNumber": "123", "BillName": "Штраф"}]},
                    }
                },
            },
        ]) as call:
            fines, price = self.provider._optional_fines("А123АА777")

        self.assertEqual(call.call_args_list[0].args[0], {
            "sources": "number2sts", "number": "А123АА777", "mode": "single",
        })
        self.assertEqual(call.call_args_list[1].args[0], {
            "sources": "gosuslugifineinfo", "sts": "74СР111477",
        })
        self.assertIsNotNone(fines)
        self.assertEqual(price, 3.30)

    def test_fines_are_skipped_without_plate(self):
        with patch.object(self.provider, "_call") as call:
            self.assertEqual(self.provider._optional_fines(None), (None, 0.0))
        call.assert_not_called()

    def test_sts_lookup_failure_does_not_break_report(self):
        from backend.providers.base import ProviderError
        with patch.object(self.provider, "_call", side_effect=ProviderError("unavailable")):
            self.assertEqual(self.provider._optional_fines("А123АА777"), (None, 0.0))


if __name__ == "__main__":
    unittest.main()
