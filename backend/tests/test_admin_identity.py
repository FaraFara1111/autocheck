"""Tests for trusted account identity-based admin authorization."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

try:
    from backend import main, wallet
    from backend.auth import is_admin_account, register_account, resolve_session
except ImportError:
    import main
    import wallet
    from auth import is_admin_account, register_account, resolve_session


class AdminIdentityTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_path = wallet.DB_PATH
        wallet.DB_PATH = Path(self.temp_dir.name) / "test.sqlite3"

    def tearDown(self):
        wallet.DB_PATH = self.original_db_path
        self.temp_dir.cleanup()

    def test_public_registration_with_configured_owner_email_is_not_admin(self):
        with patch.dict(
            os.environ,
            {
                "AUTOCHECK_ADMIN_EMAIL": "owner@example.com",
                "AUTOCHECK_ADMIN_ACCOUNT_ID": "trusted-owner-id",
            },
            clear=False,
        ):
            registration = register_account(
                email="owner@example.com",
                password="a-safe-test-password",
            )
            account = resolve_session(registration["access_token"])

            self.assertIsNotNone(account)
            self.assertNotEqual(registration["account_id"], "trusted-owner-id")
            self.assertFalse(is_admin_account(account))
            with self.assertRaises(main.HTTPException) as error:
                main.require_admin(account=account)
            self.assertEqual(error.exception.status_code, 403)
            with patch.object(main, "get_wallet_balance", return_value={}):
                self.assertFalse(main.me(account=account)["is_admin"])

    def test_only_the_configured_account_id_is_admin(self):
        with patch.dict(
            os.environ,
            {"AUTOCHECK_ADMIN_ACCOUNT_ID": "trusted-owner-id"},
            clear=False,
        ):
            trusted_account = {
                "account_id": "trusted-owner-id",
                "email": "different-email@example.com",
            }
            self.assertTrue(is_admin_account(trusted_account))
            self.assertIs(main.require_admin(account=trusted_account), trusted_account)
            with patch.object(main, "get_wallet_balance", return_value={}):
                self.assertTrue(main.me(account=trusted_account)["is_admin"])
            self.assertFalse(is_admin_account({"account_id": "another-account-id"}))

    def test_missing_trusted_account_id_disables_admin(self):
        with patch.dict(os.environ, {"AUTOCHECK_ADMIN_ACCOUNT_ID": ""}, clear=False):
            self.assertFalse(is_admin_account({"account_id": "trusted-owner-id"}))


if __name__ == "__main__":
    unittest.main()
