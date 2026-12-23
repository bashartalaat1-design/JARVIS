import unittest
from unittest.mock import patch

from jarvis.screen.controls import (
    QUALITY_CONTAINS,
    QUALITY_EXACT,
    QUALITY_PREFIX,
    UIInspectionError,
    find_control,
    match_quality,
    normalize_label,
    rank_controls,
)


def control(
    name,
    *,
    control_type="Button",
    enabled=True,
    visible=True,
    left=0,
    top=0,
    right=100,
    bottom=30,
    automation_id="",
):
    return {
        "control_type": control_type,
        "name": name,
        "automation_id": automation_id,
        "enabled": enabled,
        "visible": visible,
        "bounds": {"left": left, "top": top, "right": right, "bottom": bottom},
    }


class NormalisationTests(unittest.TestCase):
    def test_arabic_marks_and_alef_forms_fold_together(self):
        self.assertEqual(normalize_label("أَحْفَظ"), normalize_label("احفظ"))
        self.assertEqual(normalize_label("أَحْفَظ"), "احفظ")

    def test_ya_and_ta_marbuta_fold(self):
        self.assertEqual(normalize_label("مكتبة"), normalize_label("مكتبه"))
        self.assertEqual(normalize_label("على"), normalize_label("علي"))

    def test_latin_accents_and_case_fold(self):
        self.assertEqual(normalize_label("Enregistré"), "enregistre")
        self.assertEqual(normalize_label("SAVE"), normalize_label("save"))

    def test_tatweel_and_accelerator_are_not_part_of_the_name(self):
        self.assertEqual(normalize_label("&Save"), "save")
        self.assertEqual(normalize_label("حـــفظ"), "حفظ")

    def test_trailing_ellipsis_is_dropped(self):
        self.assertEqual(normalize_label("Save as..."), "save as")
        self.assertEqual(normalize_label("حفظ باسم…"), "حفظ باسم")


class MatchQualityTests(unittest.TestCase):
    def test_exact_name(self):
        self.assertEqual(match_quality("حفظ", "حفظ"), QUALITY_EXACT)
        self.assertEqual(match_quality("Save", "Save"), QUALITY_EXACT)

    def test_a_name_that_starts_with_the_words(self):
        self.assertEqual(match_quality("حفظ", "حفظ باسم"), QUALITY_PREFIX)
        self.assertEqual(match_quality("save", "Save As"), QUALITY_PREFIX)

    def test_a_name_that_contains_the_words(self):
        self.assertEqual(match_quality("حفظ", "احفظ التغييرات"), QUALITY_CONTAINS)

    def test_diacritics_do_not_stop_a_match(self):
        self.assertEqual(match_quality("احفظ", "أَحْفِظ"), QUALITY_EXACT)

    def test_a_different_word_does_not_match(self):
        self.assertIsNone(match_quality("حفظ", "إلغاء"))
        self.assertIsNone(match_quality("save", "print"))

    def test_an_empty_query_matches_nothing(self):
        self.assertIsNone(match_quality("", "حفظ"))
        self.assertIsNone(match_quality("   ", "حفظ"))


class RankingTests(unittest.TestCase):
    def test_exact_name_comes_first_even_when_listed_last(self):
        controls = [control("حفظ باسم"), control("احفظ التغييرات"), control("حفظ")]
        ranked = rank_controls(controls, "حفظ")
        self.assertEqual([item["name"] for item in ranked], ["حفظ", "حفظ باسم", "احفظ التغييرات"])
        self.assertEqual([item["quality"] for item in ranked], [QUALITY_EXACT, QUALITY_PREFIX, QUALITY_CONTAINS])

    def test_quality_beats_availability(self):
        # A disabled exact match is still the button he meant; it is ranked first
        # and the click refuses it, instead of silently clicking a prefix match.
        controls = [control("حفظ باسم"), control("حفظ", enabled=False)]
        ranked = rank_controls(controls, "حفظ")
        self.assertEqual(ranked[0]["name"], "حفظ")
        self.assertFalse(ranked[0]["enabled"])

    def test_inside_one_quality_the_enabled_visible_shorter_one_wins(self):
        controls = [
            control("حفظ", enabled=False),
            control("حفظ", visible=False),
            control("حفظ", right=400, bottom=300),
            control("حفظ"),
        ]
        ranked = rank_controls(controls, "حفظ")
        self.assertEqual(ranked[0]["bounds"], {"left": 0, "top": 0, "right": 100, "bottom": 30})

    def test_the_result_count_is_bounded(self):
        controls = [control(f"حفظ {index}") for index in range(20)]
        self.assertEqual(len(rank_controls(controls, "حفظ")), 8)
        self.assertEqual(len(rank_controls(controls, "حفظ", limit=3)), 3)
        self.assertEqual(len(rank_controls(controls, "حفظ", limit=99)), 8)

    def test_a_missing_name_is_skipped_instead_of_crashing(self):
        ranked = rank_controls([{"control_type": "Button"}, control("حفظ")], "حفظ")
        self.assertEqual(len(ranked), 1)


class FindControlTests(unittest.TestCase):
    def setUp(self):
        self.tree = {
            "status": "ok",
            "window": {"title": "مستند1 - Word", "process_id": 42, "window_handle": 7,
                       "bounds": {"left": 0, "top": 0, "right": 1200, "bottom": 800}},
            "controls": [control("حفظ", automation_id="save"), control("طباعة")],
            "count": 2,
        }

    def test_find_returns_the_ranked_matches_and_the_window(self):
        with patch("jarvis.screen.controls.inspect_foreground_window", return_value=self.tree) as inspect:
            found = find_control("حفظ")
        inspect.assert_called_once()
        self.assertEqual(found["status"], "ok")
        self.assertEqual(found["source"], "uia")
        self.assertEqual(found["window_title"], "مستند1 - Word")
        self.assertEqual(found["count"], 1)
        self.assertEqual(found["matches"][0]["automation_id"], "save")
        self.assertEqual(found["matches"][0]["quality"], QUALITY_EXACT)

    def test_the_scan_is_bounded(self):
        with patch("jarvis.screen.controls.inspect_foreground_window", return_value=self.tree) as inspect:
            find_control("حفظ", scan_limit=40)
        self.assertEqual(inspect.call_args.kwargs["limit"], 40)

    def test_an_empty_name_is_refused(self):
        with self.assertRaises(UIInspectionError):
            find_control("   ")

    def test_no_match_is_an_empty_answer_not_an_error(self):
        with patch("jarvis.screen.controls.inspect_foreground_window", return_value=self.tree):
            found = find_control("إرسال")
        self.assertEqual(found["status"], "ok")
        self.assertEqual(found["matches"], [])


if __name__ == "__main__":
    unittest.main()
