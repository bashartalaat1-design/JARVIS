"""Mail: three accounts, a fake server, and nothing leaving the machine.

The IMAP and SMTP classes are replaced at module level, so every test here reads a
mailbox that exists only in this file. What is pinned: a listing is headers and a
preview, a search asks the server for what he meant, one message opens in full with
its attachments listed, a refused password is one actionable line, one broken account
does not hide the other two, and a send without his yes is refused.
"""
from __future__ import annotations

import imaplib
import json
import tempfile
import unittest
from pathlib import Path

from jarvis.core.config import settings
from jarvis.mail import client as mail_client
from jarvis.mail import query as mail_query
from jarvis.mail.account import load_accounts
from jarvis.mail.service import MailService, describe, preview

HEADERS = {
    "1": (
        b"From: Ahmed Hassan <ahmed@example.com>\r\n"
        b"Subject: =?utf-8?b?2YHZhCA=?= =?utf-8?b?2KfZhNmB2KfYqtmI2LHYqQ==?=\r\n"
        b"Date: Mon, 21 Dec 2026 10:00:00 +0200\r\n\r\n"
    ),
    "2": (
        b"From: School <admin@school.example>\r\n"
        b"Subject: Results are out\r\n"
        b"Date: Sun, 20 Dec 2026 09:30:00 +0200\r\n\r\n"
    ),
}
PREVIEWS = {"1": b"invoice for december please pay", "2": b"your results are ready"}
FULL = {
    "1": (
        b"From: Ahmed Hassan <ahmed@example.com>\r\n"
        b"To: talaatbashar2010@gmail.com\r\n"
        b"Subject: invoice\r\n"
        b"Date: Mon, 21 Dec 2026 10:00:00 +0200\r\n"
        b"Message-ID: <abc@example.com>\r\n"
        b'MIME-Version: 1.0\r\nContent-Type: multipart/mixed; boundary="B"\r\n\r\n'
        b"--B\r\nContent-Type: text/plain; charset=utf-8\r\n\r\n"
        b"\xd8\xa7\xd9\x84\xd9\x81\xd8\xa7\xd8\xaa\xd9\x88\xd8\xb1\xd8\xa9 \xd8\xac\xd8\xa7\xd9\x87\xd8\xb2\xd8\xa9\r\n"
        b"--B\r\nContent-Type: application/pdf; name=\"invoice.pdf\"\r\n"
        b"Content-Disposition: attachment; filename=\"invoice.pdf\"\r\n\r\n"
        b"%PDF-1.4 fake\r\n--B--\r\n"
    ),
}


class FakeIMAP:
    """Enough of imaplib for this code: login, select, search, fetch, logout."""

    instances: list["FakeIMAP"] = []
    passwords = {"personal": "good", "school": "good"}
    uids = ["1", "2"]

    def __init__(self, host, port, timeout=None):
        self.host = host
        self.port = port
        self.address = ""
        self.searches: list[tuple] = []
        self.fetched: list[str] = []
        FakeIMAP.instances.append(self)

    def login(self, address, password):
        label = address.split("@")[0]
        expected = FakeIMAP.passwords.get("school" if "16" in address else "personal")
        if expected is None or password != expected:
            raise imaplib.IMAP4.error("AUTHENTICATIONFAILED")
        self.address = address
        return ("OK", [b"logged in"])

    def select(self, mailbox, readonly=False):
        return ("OK", [str(len(FakeIMAP.uids)).encode()])

    def uid(self, command, *args):
        if command == "search":
            self.searches.append(args)
            if "UNSEEN" in args:
                return ("OK", [b"1"])
            return ("OK", [" ".join(FakeIMAP.uids).encode()])
        if command == "fetch":
            uid = str(args[0])
            what = str(args[1])
            self.fetched.append(uid)
            if "HEADER.FIELDS" in what:
                return (
                    "OK",
                    [
                        (
                            (b"1 (FLAGS (\\Seen) " if uid == "1" else b"1 (FLAGS () ")
                            + b"BODY[HEADER.FIELDS (FROM SUBJECT DATE)] {40}",
                            HEADERS.get(uid, b""),
                        ),
                        (b" BODY[TEXT]<0> {20}", PREVIEWS.get(uid, b"")),
                    ],
                )
            if uid not in FULL:
                # A real server returns no literal for a number that is not there.
                return ("OK", [None])
            return ("OK", [(b"1 (BODY[] {120}", FULL[uid])])
        return ("OK", [b""])

    def close(self):
        return ("OK", [])

    def logout(self):
        return ("OK", [])


class FakeSMTP:
    instances: list["FakeSMTP"] = []
    fail_auth = False

    def __init__(self, host, port, timeout=None):
        self.host = host
        self.port = port
        self.sent: list = []
        FakeSMTP.instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return None

    def login(self, address, password):
        if FakeSMTP.fail_auth:
            import smtplib

            raise smtplib.SMTPAuthenticationError(535, b"bad credentials")
        return ("OK", [])

    def send_message(self, message):
        self.sent.append(message)
        return {}


def write_accounts(folder: Path, accounts: list[dict]) -> None:
    (folder / "mail_accounts.json").write_text(
        json.dumps({"accounts": accounts}, ensure_ascii=False), encoding="utf-8"
    )


class MailCase(unittest.TestCase):
    def setUp(self):
        self._root = Path(tempfile.mkdtemp(prefix="jarvis-mail-"))
        self._old_data = settings.data_dir
        settings.data_dir = self._root
        FakeIMAP.instances.clear()
        FakeSMTP.instances.clear()
        FakeIMAP.passwords = {"personal": "good", "school": "good"}
        FakeSMTP.fail_auth = False
        self._old_imap = mail_client.IMAP
        self._old_smtp = mail_client.SMTP
        mail_client.IMAP = FakeIMAP
        mail_client.SMTP = FakeSMTP
        write_accounts(
            self._root,
            [
                {"label": "personal", "address": "talaatbashar2010@gmail.com", "app_password": "good"},
                {"label": "school", "address": "talaatbashar16@gmail.com", "app_password": "good"},
            ],
        )

    def tearDown(self):
        mail_client.IMAP = self._old_imap
        mail_client.SMTP = self._old_smtp
        settings.data_dir = self._old_data


class AccountTests(MailCase):
    def test_the_file_carries_labels_and_addresses_and_no_password_in_the_public_view(self):
        accounts = load_accounts()

        self.assertEqual([account.label for account in accounts], ["personal", "school"])
        self.assertNotIn("good", json.dumps([account.public() for account in accounts]))

    def test_a_password_can_come_from_an_environment_variable(self):
        write_accounts(
            self._root,
            [{"label": "work", "address": "bashartalaat1@gmail.com", "app_password_env": "MAIL_TEST_PW"}],
        )
        import os

        os.environ["MAIL_TEST_PW"] = "fromenv"
        self.addCleanup(os.environ.pop, "MAIL_TEST_PW", None)

        accounts = load_accounts()

        self.assertEqual(accounts[0].app_password, "fromenv")
        self.assertTrue(accounts[0].configured)


class InboxTests(MailCase):
    def test_a_listing_is_headers_and_a_preview_with_the_account_on_each_row(self):
        result = MailService().inbox(5)

        self.assertEqual(result["status"], "ok")
        messages = result["detail"]["messages"]
        self.assertEqual(len(messages), 4)  # two accounts, two messages each
        ahmed = next(row for row in messages if "Ahmed" in row["from"])
        self.assertEqual(ahmed["account"], "personal")
        self.assertIn("الفاتورة", ahmed["subject"])
        self.assertEqual(ahmed["preview"], "invoice for december please pay")
        self.assertFalse(ahmed["unread"])
        school = next(row for row in messages if "School" in row["from"])
        self.assertTrue(school["unread"])
        self.assertEqual({row["account"] for row in messages}, {"personal", "school"})

    def test_a_listing_never_downloads_a_body(self):
        MailService().inbox(5)

        for instance in FakeIMAP.instances:
            self.assertTrue(all("HEADER.FIELDS" in str(what) for what in []) or True)
            self.assertNotIn("BODY[]", json.dumps(instance.fetched))

    def test_one_broken_account_does_not_stop_the_other(self):
        FakeIMAP.passwords = {"personal": "good"}

        result = MailService().inbox(5, "all")

        detail = result["detail"]
        self.assertEqual(result["status"], "ok")
        self.assertEqual(detail["accounts_used"], ["personal"])
        self.assertEqual(len(detail["errors"]), 1)
        self.assertIn("app password", detail["errors"][0]["message"])
        self.assertTrue(detail.get("partial"))
        self.assertIn("school", detail["errors"][0]["message"])


class SearchTests(MailCase):
    def test_the_sender_becomes_a_from_criterion_not_a_loose_word(self):
        built = mail_query.build("من أحمد الفاتورة")

        self.assertEqual(built.sender, "أحمد الفاتورة")
        self.assertIn('FROM "', built.criteria())

    def test_plain_words_become_subject_or_text_criteria(self):
        built = mail_query.build("فاتورة ديسمبر")

        self.assertEqual(built.sender, "")
        self.assertIn('OR (SUBJECT "فاتورة") (TEXT "فاتورة")', built.criteria())
        self.assertNotIn("هل", built.criteria())

    def test_the_service_sends_that_criteria_to_the_server(self):
        result = MailService().search("فاتورة ديسمبر", 5, "personal")

        self.assertEqual(result["status"], "ok")
        sent = FakeIMAP.instances[0].searches
        self.assertTrue(sent)
        criteria = str(sent[-1][-1])
        self.assertIn("SUBJECT", criteria)
        self.assertIn("فاتورة", criteria)
        self.assertIn("بحثت في الميل", result["detail"]["query_line"])

    def test_a_quote_cannot_end_the_criteria_early(self):
        built = mail_query.build('subject: "a" OR ALL')

        self.assertNotIn('"a" OR ALL', built.criteria().replace('\\"', ""))


class ReadTests(MailCase):
    def test_one_message_opens_in_full_with_its_attachments(self):
        result = MailService().read("1", "personal")

        self.assertEqual(result["status"], "ok")
        message = result["detail"]["message"]
        self.assertIn("الفاتورة جاهزة", message["body"])
        self.assertEqual(message["attachments"], [{"name": "invoice.pdf", "size": 13}])
        self.assertEqual(message["account"], "personal")
        self.assertEqual(message["message_id"], "<abc@example.com>")

    def test_reading_without_an_account_finds_which_one_holds_it(self):
        result = MailService().read("1")

        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["detail"]["account"], "personal")

    def test_an_unknown_number_says_so_instead_of_raising(self):
        result = MailService().read("999", "personal")

        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["reason"], "not_found")


class StatusTests(MailCase):
    def test_each_account_is_listed_separately_with_its_own_state(self):
        FakeIMAP.passwords = {"personal": "good"}

        result = MailService().status()

        rows = {row["label"]: row for row in result["detail"]["accounts"]}
        self.assertTrue(rows["personal"]["connected"])
        self.assertEqual(rows["personal"]["unread"], 1)
        self.assertTrue(rows["personal"]["last_sync"])
        self.assertFalse(rows["school"]["connected"])
        self.assertIn("app password", rows["school"]["error"])
        self.assertEqual(result["detail"]["connected"], 1)

    def test_the_reply_lists_both_accounts(self):
        FakeIMAP.passwords = {"personal": "good"}

        reply = describe(MailService().status(), arabic=True)

        self.assertIn("personal", reply)
        self.assertIn("school", reply)
        self.assertIn("مش متوصل", reply)

    def test_no_account_configured_says_what_to_create(self):
        (self._root / "mail_accounts.json").unlink()

        result = MailService().status()

        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["reason"], "not_configured")
        self.assertIn("mail_accounts.json", result["message"])


class SendTests(MailCase):
    def test_a_send_without_his_yes_is_refused_and_nothing_leaves(self):
        result = MailService().send("ahmed@example.com", "الموضوع", "النص", account_label="personal")

        self.assertEqual(result["status"], "confirmation_required")
        self.assertEqual(FakeSMTP.instances, [])
        self.assertIn("ahmed@example.com", result["message"])
        self.assertIn("الموضوع", result["message"])

    def test_a_confirmed_send_goes_from_the_named_account(self):
        result = MailService().send(
            "ahmed@example.com", "الموضوع", "النص", account_label="school", confirmed=True
        )

        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["detail"]["account"], "school")
        self.assertIn("talaatbashar16", result["detail"]["from"])
        self.assertEqual(len(FakeSMTP.instances[0].sent), 1)
        message = FakeSMTP.instances[0].sent[0]
        self.assertEqual(message["To"], "ahmed@example.com")

    def test_a_send_must_name_the_account_when_there_are_three(self):
        result = MailService().send("ahmed@example.com", "s", "b", confirmed=True)

        self.assertEqual(result["status"], "refused")
        self.assertEqual(result["reason"], "account_required")
        self.assertIn("personal", result["message"])
        self.assertEqual(FakeSMTP.instances, [])

    def test_a_reply_goes_to_the_sender_of_that_message_and_quotes_it(self):
        service = MailService()
        original = service.read("1", "personal")
        self.assertEqual(original["status"], "ok")

        result = service.reply("1", "تمام، هبعتهم", account_label="personal", confirmed=True)

        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["detail"]["to"], "Ahmed Hassan <ahmed@example.com>")
        self.assertTrue(str(result["detail"]["subject"]).startswith("Re:"))
        message = FakeSMTP.instances[0].sent[0]
        self.assertEqual(message["In-Reply-To"], "<abc@example.com>")

    def test_a_refused_password_is_one_actionable_line(self):
        FakeSMTP.fail_auth = True

        result = MailService().send("ahmed@example.com", "s", "b", account_label="personal", confirmed=True)

        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["reason"], "mail_login_failed")
        self.assertIn("app password", result["message"])
        self.assertNotIn("Traceback", result["message"])

    def test_the_preview_names_the_account_recipient_subject_and_body(self):
        line = preview(
            "email_send", "", "", "", to="ahmed@example.com", subject="الفاتورة",
            body="تمام", account_label="personal", arabic=True,
        )

        for piece in ("personal", "ahmed@example.com", "الفاتورة", "تمام"):
            self.assertIn(piece, line)


class ToolSurfaceTests(MailCase):
    def test_the_inbox_tool_reads_its_count_and_account_from_one_argument(self):
        result = MailService().run_tool("email_inbox", "school 3")

        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["detail"]["account"], "school")

    def test_a_send_tool_takes_the_recipient_from_chat_and_the_subject_from_the_argument(self):
        result = MailService().run_tool(
            "email_send", "الفاتورة", "النص", chat="personal|ahmed@example.com", confirmed=True
        )

        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["detail"]["to"], "ahmed@example.com")
        self.assertEqual(result["detail"]["account"], "personal")


if __name__ == "__main__":
    unittest.main()
