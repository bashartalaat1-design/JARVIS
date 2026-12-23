"""Connecting an account from inside the app, and finding what was said before.

The connect flow is the point: he types the 16 characters in a masked field, the
backend saves the account and proves the login in the same call. The password is
never echoed, never logged, and never in the file when an OS secret store exists.
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from jarvis.core.config import settings
from jarvis.mail import client as mail_client
from jarvis.mail import connect as mail_connect
from jarvis.mail.account import load_accounts
from jarvis.memory.conversation import ConversationMemory

from test_mail import FakeIMAP


class ConnectCase(unittest.TestCase):
    def setUp(self):
        self._root = Path(tempfile.mkdtemp(prefix="jarvis-connect-"))
        self._old = settings.data_dir
        settings.data_dir = self._root
        FakeIMAP.instances.clear()
        FakeIMAP.passwords = {"personal": "abcdefghijklmnop"}
        self._old_imap = mail_client.IMAP
        mail_client.IMAP = FakeIMAP
        self._keyring = mail_connect._keyring
        mail_connect._keyring = lambda: None

    def tearDown(self):
        mail_client.IMAP = self._old_imap
        mail_connect._keyring = self._keyring
        settings.data_dir = self._old


class ConnectTests(ConnectCase):
    def test_the_start_line_tells_him_nothing_needs_editing(self):
        start = mail_connect.start()

        self.assertIn("apppasswords", start["url"])
        self.assertFalse(start["needs_file"])
        self.assertTrue(start["field"]["masked"])
        self.assertIn("مش محتاج تفتح أي ملف", start["line_ar"])

    def test_a_good_password_saves_the_account_and_proves_the_login(self):
        result = mail_connect.connect("talaatbashar2010@gmail.com", "personal", "abcdefgh ijklmnop")

        self.assertTrue(result["connected"])
        self.assertEqual(result["account"]["address"], "talaatbashar2010@gmail.com")
        self.assertNotIn("abcdefgh", json.dumps(result))
        accounts = load_accounts()
        self.assertEqual(accounts[0].app_password, "abcdefghijklmnop")

    def test_the_file_is_owner_only(self):
        mail_connect.connect("talaatbashar2010@gmail.com", "personal", "abcdefghijklmnop")

        path = mail_connect.accounts_path()
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_a_refused_password_is_one_line_and_says_what_to_check(self):
        result = mail_connect.connect("talaatbashar2010@gmail.com", "personal", "wrongwrongwrong1")

        self.assertFalse(result["connected"])
        self.assertEqual(result["reason"], "login_refused")
        self.assertIn("التحقق بخطوتين", result["line_ar"])
        self.assertNotIn("Traceback", result["line_en"])

    def test_a_second_account_is_added_without_losing_the_first(self):
        mail_connect.connect("talaatbashar2010@gmail.com", "personal", "abcdefghijklmnop")
        mail_connect.connect("talaatbashar16@gmail.com", "school", "abcdefghijklmnop")

        self.assertEqual([account.label for account in load_accounts()], ["personal", "school"])

    def test_connecting_the_same_address_twice_replaces_it_instead_of_duplicating(self):
        mail_connect.connect("talaatbashar2010@gmail.com", "personal", "abcdefghijklmnop")
        mail_connect.connect("talaatbashar2010@gmail.com", "personal2", "abcdefghijklmnop")

        accounts = load_accounts()
        self.assertEqual(len(accounts), 1)
        self.assertEqual(accounts[0].label, "personal2")

    def test_a_secret_store_keeps_the_password_out_of_the_file(self):
        class Store:
            saved: dict = {}

            def set_password(self, service, address, secret):
                Store.saved[address] = secret

            def get_password(self, service, address):
                return Store.saved.get(address)

            def delete_password(self, service, address):
                Store.saved.pop(address, None)

        mail_connect._keyring = lambda: Store()
        from jarvis.mail import account as account_module

        original = account_module._keyring_password
        account_module._keyring_password = lambda address: Store.get_password(None, None, address)
        self.addCleanup(setattr, account_module, "_keyring_password", original)

        result = mail_connect.connect("talaatbashar2010@gmail.com", "personal", "abcdefghijklmnop")

        self.assertEqual(result["secret_store"], "keyring")
        text = mail_connect.accounts_path().read_text(encoding="utf-8")
        self.assertNotIn("abcdefghijklmnop", text)
        self.assertIn("app_password_keyring", text)
        self.assertEqual(load_accounts()[0].app_password, "abcdefghijklmnop")

    def test_remove_takes_an_account_out_from_the_app(self):
        mail_connect.connect("talaatbashar2010@gmail.com", "personal", "abcdefghijklmnop")
        mail_connect.connect("talaatbashar16@gmail.com", "school", "abcdefghijklmnop")

        result = mail_connect.remove("school")

        self.assertTrue(result["removed"])
        self.assertEqual([account.label for account in load_accounts()], ["personal"])

    def test_a_short_password_is_refused_before_any_network_call(self):
        result = mail_connect.connect("talaatbashar2010@gmail.com", "personal", "abc")

        self.assertEqual(result["reason"], "invalid_password")
        self.assertEqual(FakeIMAP.instances, [])


class HistoryTests(unittest.TestCase):
    def test_a_past_turn_is_found_by_its_words_with_role_and_time(self):
        root = Path(tempfile.mkdtemp(prefix="jarvis-history-"))
        memory = ConversationMemory(root / "chat.sqlite3")
        memory.add("main", "user", "ابعت لأحمد الفاتورة بتاعة ديسمبر")
        memory.add("main", "assistant", "اتبعتت")
        memory.add("main", "user", "احجز لي طيران")

        rows = memory.search("الفاتورة")

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["role"], "user")
        self.assertIn("أحمد", rows[0]["content"])
        self.assertTrue(rows[0]["created_at"])

    def test_a_search_that_matches_nothing_is_empty_not_everything(self):
        root = Path(tempfile.mkdtemp(prefix="jarvis-history2-"))
        memory = ConversationMemory(root / "chat.sqlite3")
        memory.add("main", "user", "احجز لي طيران")

        self.assertEqual(memory.search("الفاتورة"), [])

    def test_the_search_can_be_limited_to_one_conversation(self):
        root = Path(tempfile.mkdtemp(prefix="jarvis-history3-"))
        memory = ConversationMemory(root / "chat.sqlite3")
        memory.add("a", "user", "الفاتورة")
        memory.add("b", "user", "الفاتورة")

        self.assertEqual(len(memory.search("الفاتورة", conversation_id="a")), 1)


if __name__ == "__main__":
    unittest.main()
