import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend import wallet


class FreeShortCheckQuotaTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "wallet.sqlite3"
        self.db_patch = patch.object(wallet, "DB_PATH", self.db_path)
        self.db_patch.start()

    def tearDown(self):
        self.db_patch.stop()
        self.temp_dir.cleanup()

    def test_allows_three_free_checks_and_blocks_the_fourth(self):
        self.assertEqual(wallet.reserve_daily_short_check(account_id="account-1"), 2)
        self.assertEqual(wallet.reserve_daily_short_check(account_id="account-1"), 1)
        self.assertEqual(wallet.reserve_daily_short_check(account_id="account-1"), 0)
        with self.assertRaisesRegex(ValueError, "лимит"):
            wallet.reserve_daily_short_check(account_id="account-1")

    def test_quota_is_separate_for_each_account(self):
        for _ in range(3):
            wallet.reserve_daily_short_check(account_id="account-1")
        self.assertEqual(wallet.reserve_daily_short_check(account_id="account-2"), 2)

    def test_failed_provider_request_can_return_reserved_quota(self):
        wallet.reserve_daily_short_check(account_id="account-1")
        wallet.release_daily_short_check(account_id="account-1")
        self.assertEqual(wallet.reserve_daily_short_check(account_id="account-1"), 2)


if __name__ == "__main__":
    unittest.main()
