import unittest

from fastapi.testclient import TestClient

try:
    from backend.main import app
except ImportError:
    from main import app


class PrecheckAuthenticationTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    def test_short_check_requires_authenticated_session(self):
        response = self.client.post(
            "/check-car",
            json={"vin": "Y4K8844WXKB001247"},
        )
        self.assertEqual(response.status_code, 401)

    def test_full_report_requires_authenticated_session(self):
        response = self.client.post(
            "/check-car/full",
            json={"vin": "Y4K8844WXKB001247"},
        )
        self.assertEqual(response.status_code, 401)


if __name__ == "__main__":
    unittest.main()
