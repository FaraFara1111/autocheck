import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

try:
    from backend import main
    from backend.providers.base import ProviderError
except ImportError:
    import main
    from providers.base import ProviderError


ACCOUNT = {"account_id": "route-test-account", "email": "route-test@example.com"}
VIN = "Y4K8844WXKB001247"


class FakeApiPoint:
    name = "apipoint"

    def get_report(self, *, vin=None, plate=None):
        return {
            "provider": "apipoint",
            "vin": vin or VIN,
            "plate": plate,
            "price": "25.00",
            "report": {
                "fullapi": {
                    "error": False,
                    "result": {
                        "status": 4,
                        "vininfo": {
                            "reghistory": {
                                "marka": "FORD",
                                "markaModel": "FORD FOCUS",
                                "vehicle_releaseyear": "2018",
                            },
                            "dtp": {"hasDtp": False},
                        },
                    },
                }
            },
        }


class ApiPointFullReportRouteTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(main.app)
        self.dependency_override = main.app.dependency_overrides.copy()
        main.app.dependency_overrides[main.current_account] = lambda: ACCOUNT

    def tearDown(self):
        main.app.dependency_overrides.clear()
        main.app.dependency_overrides.update(self.dependency_override)

    def test_valid_apipoint_report_is_returned_and_charged_once(self):
        with (
            patch.object(main, "get_wallet_balance", return_value={"total_checks": 1}),
            patch.object(main, "get_full_report_provider", return_value=FakeApiPoint()),
            patch.object(main, "consume_check", return_value={
                "success": True,
                "balance": {"paid_checks": 0, "gift_checks": 0, "total_checks": 0},
            }) as consume,
        ):
            response = self.client.post("/check-car/full", json={"vin": VIN})

        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["provider"], "apipoint")
        self.assertEqual(body["report"]["vehicle"]["make"], "FORD")
        self.assertEqual(body["report"]["vehicle"]["model"], "FOCUS")
        self.assertEqual(body["provider_price_rub"], "25.00")
        self.assertIsNone(body["provider_pdf_url"])
        consume.assert_called_once()

    def test_invalid_provider_payload_is_not_charged(self):
        provider = FakeApiPoint()
        provider.get_report = lambda **kwargs: {
            "provider": "apipoint",
            "vin": VIN,
            "report": None,
        }
        with (
            patch.object(main, "get_wallet_balance", return_value={"total_checks": 1}),
            patch.object(main, "get_full_report_provider", return_value=provider),
            patch.object(main, "consume_check") as consume,
        ):
            response = self.client.post("/check-car/full", json={"vin": VIN})

        self.assertEqual(response.status_code, 502)
        self.assertIn("не вернул данные", response.json()["detail"].lower())
        consume.assert_not_called()

    def test_provider_error_is_not_charged(self):
        provider = FakeApiPoint()
        provider.get_report = lambda **kwargs: (_ for _ in ()).throw(
            ProviderError("ApiPoint недоступен")
        )
        with (
            patch.object(main, "get_wallet_balance", return_value={"total_checks": 1}),
            patch.object(main, "get_full_report_provider", return_value=provider),
            patch.object(main, "consume_check") as consume,
        ):
            response = self.client.post("/check-car/full", json={"vin": VIN})

        self.assertEqual(response.status_code, 502)
        consume.assert_not_called()


if __name__ == "__main__":
    unittest.main()
