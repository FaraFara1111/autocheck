import unittest
from unittest.mock import patch

try:
    from backend.main import is_admin_account
except ImportError:
    from main import is_admin_account


class AdminAccountIdAuthorizationTests(unittest.TestCase):
    def test_matching_account_id_is_admin(self):
        account = {"account_id": "account-123", "email": "owner@example.com"}
        self.assertTrue(is_admin_account(account, "account-123"))

    def test_different_account_id_is_not_admin_even_with_matching_email(self):
        account = {"account_id": "account-123", "email": "owner@example.com"}
        with patch.dict("os.environ", {"AUTOCHECK_ADMIN_EMAIL": "owner@example.com"}, clear=False):
            self.assertFalse(is_admin_account(account, "another-account"))

    def test_missing_configured_id_disables_admin_access(self):
        account = {"account_id": "account-123", "email": "owner@example.com"}
        self.assertFalse(is_admin_account(account, ""))

    def test_missing_account_id_is_not_admin(self):
        self.assertFalse(is_admin_account({"email": "owner@example.com"}, "account-123"))


if __name__ == "__main__":
    unittest.main()
