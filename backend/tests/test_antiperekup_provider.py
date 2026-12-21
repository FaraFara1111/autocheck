import unittest

try:
    from backend.providers.antiperekup import AntiperekupProvider
    from backend.providers.base import ProviderError
except ImportError:
    from providers.antiperekup import AntiperekupProvider
    from providers.base import ProviderError


class AntiperekupProviderTests(unittest.TestCase):
    def test_status_does_not_expose_api_key(self):
        provider = AntiperekupProvider()
        provider.api_key = "secret-test-key"
        status = provider.status()
        self.assertTrue(status["configured"])
        self.assertNotIn("secret-test-key", str(status))

    def test_full_report_returns_official_pdf_and_vehicle_fields(self):
        provider = AntiperekupProvider()
        provider.api_key = "test-key"
        provider._create_request = lambda method, **query: {
            "id": "request-1", "status": "queued", "price": 39
        }
        provider._wait_for_result = lambda created, report: {
            "id": "request-1",
            "status": "done",
            "price": 39,
            "result": {
                "vin": "XTA210990Y2766389",
                "make_model": "LADA 21099",
                "year": "2000",
                "color": "Серебристый",
                "pdf_url": "https://antiperekup-app.ru/api/b2b/pdf/example?sig=abc",
                "pdf_url_expires_at": "2026-12-15T12:00:00+03:00",
            },
        }

        result = provider.get_report(vin="XTA210990Y2766389")

        self.assertEqual(result["provider"], "antiperekup")
        self.assertEqual(result["price"], 39)
        self.assertEqual(result["vehicle"]["make"], "LADA")
        self.assertEqual(result["vehicle"]["model"], "21099")
        self.assertTrue(result["pdf_url"].startswith("https://antiperekup-app.ru/"))
        self.assertEqual(result["request_id"], "request-1")

    def test_rejects_pdf_url_from_untrusted_host(self):
        provider = AntiperekupProvider()
        provider.api_key = "test-key"
        provider._create_request = lambda method, **query: {
            "id": "request-1", "status": "queued", "price": 39
        }
        provider._wait_for_result = lambda created, report: {
            "id": "request-1",
            "status": "done",
            "result": {"pdf_url": "https://evil.example/report.pdf"},
        }
        with self.assertRaises(Exception):
            provider.get_report(vin="XTA210990Y2766389")


    def test_polling_retries_temporary_network_errors_after_request_creation(self):
        provider = AntiperekupProvider()
        provider.api_key = "test-key"
        provider.poll_interval = 5
        calls = []

        def request(method, path, payload=None):
            calls.append((method, path))
            if len(calls) <= 2:
                raise ProviderError("Не удалось связаться с API Антиперекуп")
            return {
                "id": "request-1",
                "status": "done",
                "result": {
                    "pdf_url": "https://antiperekup-app.ru/api/b2b/pdf/example?sig=abc"
                },
            }

        provider._request = request
        from unittest.mock import patch
        with patch("backend.providers.antiperekup.time.sleep", return_value=None):
            result = provider._wait_for_result(
                {"id": "request-1", "status": "queued"},
                report=True,
            )

        self.assertEqual(result["status"], "done")
        self.assertEqual(len(calls), 3)
        self.assertTrue(calls[0][1].endswith("/request-1"))

    def test_resolves_plate_before_creating_pdf_report(self):
        provider = AntiperekupProvider()
        provider.api_key = "test-key"
        calls = []

        def create(method, **query):
            calls.append((method, query))
            return {"id": f"request-{len(calls)}", "status": "queued", "price": 7 if method == "vin_by_plate" else 39}

        def wait(created, report):
            if report:
                return {
                    "id": created["id"], "status": "done", "price": 39,
                    "result": {
                        "vin": "XTA210990Y2766389",
                        "make_model": "LADA 21099",
                        "pdf_url": "https://antiperekup-app.ru/api/b2b/pdf/example?sig=abc",
                    },
                }
            return {
                "id": created["id"], "status": "done",
                "result": {"found": True, "vin": "XTA210990Y2766389"},
            }

        provider._create_request = create
        provider._wait_for_result = wait
        result = provider.get_report(plate="А123ВС777")

        self.assertEqual(calls[0][0], "vin_by_plate")
        self.assertEqual(calls[1][0], "report")
        self.assertEqual(calls[1][1]["vin"], "XTA210990Y2766389")
        self.assertEqual(result["plate"], "А123ВС777")


if __name__ == "__main__":
    unittest.main()
