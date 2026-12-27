import unittest
from urllib.parse import parse_qs, urlparse

from backend.payanyway import (
    PayAnyWayConfig,
    PayAnyWayError,
    create_payment_url,
    response_signature,
    verify_check_request,
    verify_pay_notification,
)


class PayAnyWayProtocolTests(unittest.TestCase):
    def setUp(self):
        self.config = PayAnyWayConfig("54600817", "QWERTY", "0")

    def test_payment_signature_matches_moneta_documented_example(self):
        url = create_payment_url(
            config=self.config, transaction_id="FF790ABCD", amount="120.25"
        )
        params = parse_qs(urlparse(url).query)
        self.assertTrue(url.startswith("https://www.payanyway.ru/assistant.htm?"))
        self.assertEqual(
            params["MNT_SIGNATURE"][0],
            "c8222aef6362c7f1239ccdc729d1a200",
        )
        self.assertNotIn("MNT_SUBSCRIBER_ID", params)

    def test_success_and_fail_urls_are_included_in_checkout(self):
        success = "https://autocheck.example/"
        failure = "https://autocheck.example/"
        url = create_payment_url(
            config=self.config,
            transaction_id="FF790ABCD",
            amount="180.00",
            success_url=success,
            fail_url=failure,
        )
        params = parse_qs(urlparse(url).query)
        self.assertEqual(params["MNT_SUCCESS_URL"], [success])
        self.assertEqual(params["MNT_FAIL_URL"], [failure])

    def test_optional_subscriber_is_included_only_when_supplied(self):
        url = create_payment_url(
            config=self.config,
            transaction_id="FF790ABCD",
            amount="120.25",
            subscriber_id="customer-42",
        )
        params = parse_qs(urlparse(url).query)
        self.assertEqual(params["MNT_SUBSCRIBER_ID"], ["customer-42"])
        self.assertEqual(
            params["MNT_SIGNATURE"][0],
            "b3a7e49f91c47ea8fc1935d1e1825bb1",
        )

    def test_check_signature_matches_moneta_documented_example(self):
        payload = {
            "MNT_COMMAND": "CHECK",
            "MNT_ID": "54600817",
            "MNT_TRANSACTION_ID": "FF790ABCD",
            "MNT_AMOUNT": "120.25",
            "MNT_CURRENCY_CODE": "RUB",
            "MNT_TEST_MODE": "0",
            "MNT_SIGNATURE": "ea2d49048bdf11857f1b50270aedbc8d",
        }
        self.assertTrue(verify_check_request(payload, self.config))

    def test_pay_notification_matches_moneta_documented_example(self):
        payload = {
            "MNT_ID": "54600817",
            "MNT_TRANSACTION_ID": "FF790ABCD",
            "MNT_OPERATION_ID": "123456",
            "MNT_AMOUNT": "120.25",
            "MNT_CURRENCY_CODE": "RUB",
            "MNT_TEST_MODE": "0",
            "MNT_SIGNATURE": "69bdf9bd91820b8f7b4c4b25d3d22dfa",
        }
        result = verify_pay_notification(
            payload=payload,
            config=self.config,
            expected_transaction_id="FF790ABCD",
            expected_amount=120.25,
        )
        self.assertEqual(result["operation_id"], "123456")
        self.assertEqual(result["amount"], "120.25")

    def test_rejects_wrong_order_amount_and_modified_signature(self):
        payload = {
            "MNT_ID": "54600817",
            "MNT_TRANSACTION_ID": "FF790ABCD",
            "MNT_OPERATION_ID": "123456",
            "MNT_AMOUNT": "120.25",
            "MNT_CURRENCY_CODE": "RUB",
            "MNT_TEST_MODE": "0",
            "MNT_SIGNATURE": "69bdf9bd91820b8f7b4c4b25d3d22dfa",
        }
        with self.assertRaises(PayAnyWayError):
            verify_pay_notification(
                payload=payload, config=self.config,
                expected_transaction_id="OTHER", expected_amount=120.25,
            )
        with self.assertRaises(PayAnyWayError):
            verify_pay_notification(
                payload=payload, config=self.config,
                expected_transaction_id="FF790ABCD", expected_amount=180,
            )
        payload["MNT_AMOUNT"] = "120.26"
        with self.assertRaises(PayAnyWayError):
            verify_pay_notification(
                payload=payload, config=self.config,
                expected_transaction_id="FF790ABCD", expected_amount=120.25,
            )

    def test_acknowledgement_signature_matches_moneta_documented_example(self):
        self.assertEqual(
            response_signature(
                result_code="402",
                merchant_id="54600817",
                transaction_id="FF790ABCD",
                config=self.config,
            ),
            "5ebb58862cf8781b62bcc2cc8d66913e",
        )


if __name__ == "__main__":
    unittest.main()
