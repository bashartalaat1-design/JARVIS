"""His browser profile, not a fresh one, and never a password.

What is pinned here: the site names he uses resolve to the right addresses, the
command line names his existing profile and never a temporary user data directory,
a sign-in page is reported in one line and nothing is typed into it, and no browser
installed is a refusal rather than a crash. Nothing in this file opens a window: the
launch is replaced.
"""
from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import patch

from jarvis.browser import profile as browser_profile
from jarvis.browser import session as browser_session


class SiteTests(unittest.TestCase):
    def test_the_names_he_uses_resolve_to_their_sites(self):
        for name, url in (
            ("gmail", "https://mail.google.com/"),
            ("الايميل", "https://mail.google.com/"),
            ("ايميل", "https://mail.google.com/"),
            ("drive", "https://drive.google.com/"),
            ("جيت هاب", "https://github.com/"),
            ("youtube studio", "https://studio.youtube.com/"),
        ):
            with self.subTest(name=name):
                resolved, _label = browser_profile.resolve_site(name)
                self.assertEqual(resolved, url)

    def test_a_prefix_and_a_suffix_are_ignored(self):
        self.assertEqual(browser_profile.resolve_site("افتح جيميل")[0], "https://mail.google.com/")
        self.assertEqual(browser_profile.resolve_site("open drive in chrome")[0], "https://drive.google.com/")

    def test_an_address_he_writes_is_opened_as_it_is(self):
        self.assertEqual(browser_profile.resolve_site("example.com/x")[0], "https://example.com/x")
        self.assertEqual(browser_profile.resolve_site("https://example.com/x")[0], "https://example.com/x")

    def test_nothing_recognisable_is_nothing(self):
        self.assertEqual(browser_profile.resolve_site("حاجة مش مفهومة"), ("", ""))


class CommandLineTests(unittest.TestCase):
    def test_the_command_names_his_profile_and_never_a_temporary_one(self):
        profile = browser_profile.BrowserProfile(
            name="chrome",
            executable=Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
            user_data_dir=Path(r"C:\Users\Bashar\AppData\Local\Google\Chrome\User Data"),
        )

        command = profile.arguments("https://mail.google.com/")

        self.assertEqual(command[0], r"C:\Program Files\Google\Chrome\Application\chrome.exe")
        self.assertIn("--profile-directory=Default", command)
        self.assertEqual(command[-1], "https://mail.google.com/")
        self.assertNotIn("--user-data-dir", " ".join(command))
        self.assertNotIn("--incognito", " ".join(command))

    def test_a_browser_with_no_profile_directory_is_still_started_on_the_page(self):
        profile = browser_profile.BrowserProfile(name="edge", executable=Path("/usr/bin/msedge"), user_data_dir=None)

        self.assertEqual(profile.arguments("https://x.example/"), ["/usr/bin/msedge", "https://x.example/"])

    def test_the_public_view_says_which_profile_and_never_a_path_to_a_login(self):
        profile = browser_profile.BrowserProfile(
            name="chrome", executable=Path("chrome.exe"), user_data_dir=Path("/tmp/User Data")
        )

        public = profile.public()

        self.assertEqual(public["browser"], "chrome")
        self.assertTrue(public["signed_in_profile"])
        self.assertNotIn("User Data", str(public))


class SignInTests(unittest.TestCase):
    def test_a_sign_in_title_is_recognised_in_both_languages(self):
        for title in ("Sign in - Google Accounts", "تسجيل الدخول - حسابات Google", "Log in to GitHub"):
            with self.subTest(title=title):
                self.assertTrue(browser_profile.looks_like_sign_in(title))

    def test_an_ordinary_title_is_not_a_sign_in_page(self):
        self.assertFalse(browser_profile.looks_like_sign_in("Inbox (3) - talaatbashar2010@gmail.com - Gmail"))
        self.assertFalse(browser_profile.looks_like_sign_in(""))

    def test_a_sign_in_page_is_one_line_and_nothing_is_typed(self):
        result = {
            "status": "ok",
            "action": "browser_session",
            "detail": {"browser": "chrome", "url": "https://mail.google.com/", "site": "gmail",
                       "sign_in_page": True},
        }

        reply = browser_session.describe(result, arabic=True)

        self.assertIn("تسجيل دخول", reply)
        self.assertIn("دورك", reply)
        self.assertEqual(reply.count("\n"), 0)


class LaunchTests(unittest.TestCase):
    def test_no_browser_installed_is_a_refusal_not_a_crash(self):
        with patch.object(browser_profile, "find_profiles", return_value=[]):
            result = browser_session.open_site("gmail")

        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["reason"], "no_browser")

    def test_nothing_named_is_a_refusal_with_the_list(self):
        result = browser_session.open_site("")

        self.assertEqual(result["status"], "refused")
        self.assertIn("gmail", result["detail"]["sites"])

    def test_the_launch_reports_what_actually_opened(self):
        profile = browser_profile.BrowserProfile(name="chrome", executable=Path("/usr/bin/google-chrome"),
                                                 user_data_dir=None)
        with patch.object(browser_profile, "find_profiles", return_value=[profile]), patch.object(
            browser_profile.subprocess, "Popen"
        ) as popen, patch.object(browser_profile, "front_window_title", return_value="Gmail"):
            popen.return_value.pid = 4242
            result = browser_session.open_site("gmail")

        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["detail"]["browser"], "chrome")
        self.assertEqual(result["detail"]["process_id"], 4242)
        self.assertFalse(result["detail"]["sign_in_page"])
        self.assertIn("Gmail", result["detail"]["window_title"])
        popen.assert_called_once()

    def test_a_browser_that_will_not_start_is_reported(self):
        profile = browser_profile.BrowserProfile(name="chrome", executable=Path("/usr/bin/google-chrome"),
                                                 user_data_dir=None)
        with patch.object(browser_profile, "find_profiles", return_value=[profile]), patch.object(
            browser_profile.subprocess, "Popen", side_effect=OSError("denied")
        ):
            result = browser_session.open_site("gmail")

        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["reason"], "launch_failed")
        self.assertIn("denied", result["message"])


if __name__ == "__main__":
    unittest.main()
