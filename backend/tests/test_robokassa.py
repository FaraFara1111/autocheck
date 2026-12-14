from decimal import Decimal
from urllib.parse import parse_qs, urlparse
import hashlib
import unittest

from backend.robokassa import (
    RobokassaConfig,
    RobokassaError,
    create_payment_url,
    verify_result_callback,
)


class RobokassaPrimitivesTests(unittest.TestCase):
    def setUp(self):
        self.config = RobokassaConfig(
            merchant_login="autocheck-test",
            password1="password-one",
            password2="password-two",
            hash_method="md5",
            test_mode=True,
        )

    def test_payment_url_contains_signed_invoice_and_test_flag(self):
        url = create_payment_url(
            config=self.config,
            invoice_id=123,
            amount=180,
            description="Полный отчёт AutoCheck",
            custom_params={"Shp_order": "123"},
        )
        params = parse_qs(urlparse(url).query)
        self.assertEqual(params["OutSum"], ["180.00"])
        self.assertEqual(params["InvId"], ["123"])
        self.assertEqual(params["IsTest"], ["1"])
        expected = hashlib.md5(
            b"autocheck-test:180.00:123:password-one:Shp_order=123"
        ).hexdigest()
        self.assertEqual(params["SignatureValue"], [expected])

    def test_callback_verifies_signature_and_returns_fee(self):
        payload = {
            "OutSum": "180.000000",
            "InvId": "123",
            "Fee": "5.40",
            "PaymentMethod": "BankCard",
            "Shp_order": "123",
        }
        payload["SignatureValue"] = hashlib.md5(
            b"180.000000:123:password-two:Shp_order=123"
        ).hexdigest()
        result = verify_result_callback(
            config=self.config,
            payload=payload,
            expected_invoice_id=123,
            expected_amount=Decimal("180.00"),
        )
        self.assertEqual(result["amount"], Decimal("180.00"))
        self.assertEqual(result["fee"], Decimal("5.40"))
        self.assertEqual(result["payment_method"], "BankCard")

    def test_callback_rejects_wrong_amount(self):
        payload = {
            "OutSum": "179.00",
            "InvId": "123",
            "SignatureValue": hashlib.md5(b"179.00:123:password-two").hexdigest(),
        }
        with self.assertRaisesRegex(RobokassaError, "amount"):
            verify_result_callback(
                config=self.config,
                payload=payload,
                expected_invoice_id=123,
                expected_amount=180,
            )

    def test_callback_rejects_wrong_signature(self):
        payload = {
            "OutSum": "180.00",
            "InvId": "123",
            "SignatureValue": "0" * 32,
        }
        with self.assertRaisesRegex(RobokassaError, "signature"):
            verify_result_callback(
                config=self.config,
                payload=payload,
                expected_invoice_id=123,
                expected_amount=180,
            )

    def test_custom_params_are_sorted_for_signature(self):
        payload = {
            "OutSum": "180.00",
            "InvId": "123",
            "Shp_z": "last",
            "Shp_a": "first",
        }
        payload["SignatureValue"] = hashlib.md5(
            b"180.00:123:password-two:Shp_a=first:Shp_z=last"
        ).hexdigest()
        result = verify_result_callback(
            config=self.config,
            payload=payload,
            expected_invoice_id=123,
            expected_amount=180,
        )
        self.assertEqual(result["invoice_id"], 123)

    def test_invalid_custom_parameter_name_is_rejected(self):
        with self.assertRaises(RobokassaError):
            create_payment_url(
                config=self.config,
                invoice_id=1,
                amount=180,
                description="Full report",
                custom_params={"order": "1"},
            )


if __name__ == "__main__":
    unittest.main()
