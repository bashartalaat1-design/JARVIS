import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from jarvis.apps.catalog import BuiltinApp, make_entry, normalize
from jarvis.apps.service import (
    AmbiguousAppError,
    AppLaunchError,
    AppLauncher,
    AppNotFoundError,
    PendingAppPreviews,
)


def touch(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"")
    return path


class LauncherFixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.user_menu = self.root / "StartMenuUser" / "Programs"
        self.all_users_menu = self.root / "StartMenuCommon" / "Programs"

        touch(self.user_menu / "WhatsApp.lnk")
        touch(self.user_menu / "Google Chrome.lnk")
        touch(self.user_menu / "Visual Studio Code.lnk")
        touch(self.user_menu / "Photos.lnk")
        touch(self.user_menu / "Accessories" / "Calculator.lnk")
        touch(self.user_menu / "Uninstall WhatsApp.lnk")
        touch(self.all_users_menu / "Photos Legacy.lnk")
        touch(self.all_users_menu / "Microsoft Word.lnk")

        self.directories = [
            (self.user_menu, "start_menu_user"),
            (self.all_users_menu, "start_menu_all_users"),
        ]

    def tearDown(self):
        self.temp.cleanup()

    def launcher(self, builtins=()) -> AppLauncher:
        return AppLauncher(
            start_menu_dirs=self.directories,
            builtins=builtins,
            environ={},
            store_families={},
        )


class StartMenuIndexTests(LauncherFixture):
    def test_indexes_both_start_menus(self):
        names = {app["name"] for app in self.launcher().list_apps()}
        self.assertIn("WhatsApp", names)
        self.assertIn("Photos Legacy", names)
        self.assertIn("Microsoft Word", names)
        self.assertIn("Calculator", names)

    def test_skips_uninstallers(self):
        names = {app["name"] for app in self.launcher().list_apps()}
        self.assertNotIn("Uninstall WhatsApp", names)

    def test_ids_are_stable_across_indexes(self):
        first = {app["name"]: app["id"] for app in self.launcher().list_apps()}
        second = {app["name"]: app["id"] for app in self.launcher().list_apps()}
        self.assertEqual(first, second)
        self.assertTrue(all(app_id.startswith("app-") for app_id in first.values()))

    def test_list_does_not_expose_paths(self):
        app = next(item for item in self.launcher().list_apps() if item["name"] == "WhatsApp")
        self.assertEqual(set(app), {"id", "name", "source", "kind"})

    def test_normalize_handles_diacritics_and_letter_shapes(self):
        self.assertEqual(normalize("وَاتْسَاب"), "واتساب")
        self.assertEqual(normalize("أحمد"), "احمد")
        self.assertEqual(normalize("WhatsApp Desktop!"), "whatsapp desktop")
        self.assertEqual(normalize("ــواتساب"), "واتساب")


class MatchTests(LauncherFixture):
    def test_matches_english_name(self):
        result = self.launcher().resolve("WhatsApp")
        self.assertEqual(result.status, "matched")
        self.assertEqual(result.app.name, "WhatsApp")

    def test_is_case_insensitive(self):
        self.assertEqual(self.launcher().resolve("whatsapp").status, "matched")
        self.assertEqual(self.launcher().resolve("WHATSAPP").status, "matched")

    def test_matches_arabic_alias(self):
        for spoken in ("واتساب", "وَاتْسَاب", "الواتساب", "واتس اب", "وتساب"):
            with self.subTest(spoken=spoken):
                result = self.launcher().resolve(spoken)
                self.assertEqual(result.status, "matched", spoken)
                self.assertEqual(result.app.name, "WhatsApp")

    def test_matches_arabic_alias_for_english_only_shortcut(self):
        self.assertEqual(self.launcher().resolve("وورد").app.name, "Microsoft Word")

    def test_ignores_filler_words(self):
        for spoken in ("افتح لي واتساب", "شغل برنامج الواتساب", "open whatsapp please", "open the app whatsapp"):
            with self.subTest(spoken=spoken):
                self.assertEqual(self.launcher().resolve(spoken).app.name, "WhatsApp", spoken)

    def test_matches_partial_names(self):
        self.assertEqual(self.launcher().resolve("chrome").app.name, "Google Chrome")
        self.assertEqual(self.launcher().resolve("visual studio").app.name, "Visual Studio Code")
        self.assertEqual(self.launcher().resolve("word").app.name, "Microsoft Word")

    def test_exact_name_beats_prefix(self):
        result = self.launcher().resolve("Photos")
        self.assertEqual(result.status, "matched")
        self.assertEqual(result.app.name, "Photos")

    def test_ambiguous_name_returns_candidates(self):
        result = self.launcher().resolve("photo")
        self.assertEqual(result.status, "ambiguous")
        names = {candidate["name"] for candidate in result.candidates}
        self.assertEqual(names, {"Photos", "Photos Legacy"})

    def test_ambiguous_preview_raises_with_candidates(self):
        with self.assertRaises(AmbiguousAppError) as raised:
            self.launcher().preview("photo")
        self.assertEqual(len(raised.exception.candidates), 2)

    def test_unknown_app_is_not_found(self):
        result = self.launcher().resolve("some program that is not installed")
        self.assertEqual(result.status, "not_found")
        with self.assertRaises(AppNotFoundError):
            self.launcher().preview("some program that is not installed")

    def test_path_like_names_never_match(self):
        for spoken in (r"C:\Windows\System32\cmd.exe", "../../../bin/sh", "cmd.exe /c whoami"):
            with self.subTest(spoken=spoken):
                self.assertEqual(self.launcher().resolve(spoken).status, "not_found", spoken)

    def test_resolve_by_stable_id(self):
        app = next(item for item in self.launcher().list_apps() if item["name"] == "WhatsApp")
        result = self.launcher().resolve(app["id"])
        self.assertEqual(result.status, "matched")
        self.assertEqual(result.app.id, app["id"])


class PreviewTokenTests(LauncherFixture):
    def test_preview_does_not_launch(self):
        with patch("jarvis.apps.service._open_target") as opener, patch(
            "jarvis.apps.service.subprocess.Popen"
        ) as popen:
            preview = self.launcher().preview("whatsapp")
        opener.assert_not_called()
        popen.assert_not_called()
        self.assertTrue(preview["requires_confirmation"])
        self.assertEqual(preview["app"]["name"], "WhatsApp")
        self.assertEqual(preview["expires_in_seconds"], AppLauncher.PREVIEW_TTL_SECONDS)

    def test_requires_confirmation_flag(self):
        launcher = self.launcher()
        preview = launcher.preview("whatsapp")
        with self.assertRaises(PermissionError):
            launcher.execute(preview["preview_id"], confirmed=False)
        # The token survives a refused confirmation and can still be spent once.
        with patch("jarvis.apps.service._open_target"):
            self.assertEqual(launcher.execute(preview["preview_id"], confirmed=True)["status"], "launched")

    def test_preview_is_single_use(self):
        launcher = self.launcher()
        preview = launcher.preview("whatsapp")
        with patch("jarvis.apps.service._open_target") as opener:
            launcher.execute(preview["preview_id"], confirmed=True)
            opener.assert_called_once()
            with self.assertRaises(PermissionError):
                launcher.execute(preview["preview_id"], confirmed=True)

    def test_expired_preview_is_rejected(self):
        launcher = self.launcher()
        launcher.PREVIEW_TTL_SECONDS = 0
        preview = launcher.preview("whatsapp")
        with patch("jarvis.apps.service._open_target") as opener:
            with self.assertRaises(PermissionError):
                launcher.execute(preview["preview_id"], confirmed=True)
        opener.assert_not_called()

    def test_unknown_token_is_rejected(self):
        with self.assertRaises(PermissionError):
            self.launcher().execute("x" * 40, confirmed=True)

    def test_cancel_invalidates_token(self):
        launcher = self.launcher()
        preview = launcher.preview("whatsapp")
        self.assertTrue(launcher.cancel(preview["preview_id"]))
        self.assertFalse(launcher.cancel(preview["preview_id"]))
        with self.assertRaises(PermissionError):
            launcher.execute(preview["preview_id"], confirmed=True)


class LaunchSafetyTests(LauncherFixture):
    def test_shortcut_launch_goes_through_windows_shell_open(self):
        launcher = self.launcher()
        preview = launcher.preview("whatsapp")
        with patch("jarvis.apps.service._open_target") as opener:
            result = launcher.execute(preview["preview_id"], confirmed=True)
        expected = str(self.user_menu / "WhatsApp.lnk")
        opener.assert_called_once_with(expected)
        self.assertTrue(result["completed"])
        self.assertEqual(result["app"]["name"], "WhatsApp")

    def test_shortcut_outside_start_menu_is_rejected(self):
        outside = touch(self.root / "Elsewhere" / "Evil.lnk")
        entry = make_entry(name="Evil", source="start_menu_user", kind="shortcut", target=str(outside))
        with self.assertRaises(AppLaunchError):
            self.launcher().validate(entry)

    def test_executable_outside_builtin_map_is_rejected(self):
        entry = make_entry(name="Shell", source="builtin", kind="executable", target="/bin/sh")
        with self.assertRaises(AppLaunchError):
            self.launcher().validate(entry)

    def test_aumid_outside_builtin_map_is_rejected(self):
        entry = make_entry(name="Store", source="builtin", kind="aumid", target="Unknown.Package_x!App")
        with self.assertRaises(AppLaunchError):
            self.launcher().validate(entry)

    def test_builtin_executable_launches_without_shell(self):
        executable = touch(self.root / "Apps" / "FakeApp.exe")
        builtin = BuiltinApp(key="fakeapp", name="Fake App", aliases=("فيك اب",), executables=(str(executable),))
        launcher = self.launcher(builtins=(builtin,))
        preview = launcher.preview("فيك اب")
        self.assertEqual(preview["app"]["kind"], "executable")

        process = MagicMock(pid=777)
        with patch("jarvis.apps.service.subprocess.Popen", return_value=process) as popen:
            result = launcher.execute(preview["preview_id"], confirmed=True)

        args, kwargs = popen.call_args
        self.assertEqual(args[0], [str(executable)])
        self.assertFalse(kwargs["shell"])
        self.assertEqual(result["process_id"], 777)
        self.assertEqual(result["status"], "launched")


class PendingPreviewTests(unittest.TestCase):
    def test_take_returns_the_preview_once(self):
        pending = PendingAppPreviews()
        pending.remember("conv-a", "token-1")
        self.assertEqual(pending.take("conv-a"), "token-1")
        self.assertIsNone(pending.take("conv-a"))

    def test_conversations_are_isolated(self):
        pending = PendingAppPreviews()
        pending.remember("conv-a", "token-a")
        pending.remember("conv-b", "token-b")
        self.assertEqual(pending.take("conv-b"), "token-b")
        self.assertEqual(pending.take("conv-a"), "token-a")

    def test_expired_entry_is_forgotten(self):
        pending = PendingAppPreviews(ttl_seconds=0)
        pending.remember("conv-a", "token-1")
        self.assertIsNone(pending.take("conv-a"))

    def test_clear_removes_the_entry(self):
        pending = PendingAppPreviews()
        pending.remember("conv-a", "token-1")
        pending.clear("conv-a")
        self.assertIsNone(pending.take("conv-a"))

    def test_oldest_entry_is_dropped_when_full(self):
        pending = PendingAppPreviews(max_entries=2)
        pending.remember("conv-a", "token-a")
        pending.remember("conv-b", "token-b")
        pending.remember("conv-c", "token-c")
        self.assertIsNone(pending.take("conv-a"))
        self.assertEqual(pending.take("conv-c"), "token-c")


if __name__ == "__main__":
    unittest.main()
