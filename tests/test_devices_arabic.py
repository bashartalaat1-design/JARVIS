"""Tests for jarvis.devices.arabic: the article and the preposition are the bug."""

from __future__ import annotations

import pytest

from jarvis.devices.arabic import (
    PAIRING_VERBS,
    PHONE_TERMS,
    TV_TERMS,
    describe_device,
    device_of,
    find_matches,
    nearest_to_verb,
    normalize,
    tokens,
    verb_index,
)


@pytest.mark.parametrize(
    "text,expected",
    [
        ("اربط بالتلفون", "phone"),
        ("اربط بالهاتف", "phone"),
        ("اربط الموبايل", "phone"),
        ("وصل الموبايل", "phone"),
        ("وصل الجوال", "phone"),
        ("شغّل يوتيوب على التلفزيون", "tv"),
        ("التلفزيون نايم", "tv"),
        ("افتح يوتيوب على الشاشة", "tv"),
        ("اربط الريموت", "tv"),
        ("قول للجوال يفتح", "phone"),
        ("open it on the tv", "tv"),
        ("connect the phone", "phone"),
        ("الاندرويد بتاعي", "phone"),
        ("الموبايلات", "phone"),
        ("اربط التلفزيون", "tv"),
        ("غير اعدادات البطاريه في التلفون وخلي الشاشه متقفلش", "phone"),
        ("الشاشة بتاعة التلفزيون", "tv"),
        ("الشاشة مش بتقفل", "tv"),
        ("سكرين التلفون", "phone"),
    ],
)
def test_the_sentence_names_the_device(text, expected):
    status, matches = device_of(text)
    assert status == expected
    assert matches


@pytest.mark.parametrize(
    "text",
    [
        "افتح يوتيوب",
        "اربط",
        "وصلت البيت",
        "شغّل الموسيقى",
        "النت وقع",
        "افتح جوجل",
    ],
)
def test_no_device_word_means_no_device(text):
    assert device_of(text) == (None, [])


def test_the_glued_preposition_is_what_broke_it():
    # «بالتلفون» is بال + تلفون. A whole-token list finds nothing here.
    assert "تلفون" in PHONE_TERMS
    assert find_matches("بالتلفون", PHONE_TERMS, "phone")
    assert find_matches("للموبايل", PHONE_TERMS, "phone")
    assert find_matches("والجوال", PHONE_TERMS, "phone")


def test_a_word_that_only_looks_like_a_prefix_is_not_stripped_into_a_match():
    # «كتاب» starts with ك but must not become «تاب», and «بلكونة» must not become a device.
    assert device_of("هات الكتاب")[0] is None
    assert device_of("افتح البلكونة")[0] is None


def test_the_phones_own_screen_is_not_the_tv():
    # His real sentence: the battery request was read as a TV order.
    status, matches = device_of("غير اعدادات البطاريه في التلفون وخلي الشاشه متقفلش")
    assert status == "phone"
    assert {m.device for m in matches} == {"phone"}


def test_a_lone_screen_word_still_means_the_tv():
    assert device_of("افتح يوتيوب على الشاشة")[0] == "tv"


def test_both_devices_named_is_reported_as_both():
    status, matches = device_of("اربط الموبايل على التلفزيون")
    assert status == "both"
    assert {m.device for m in matches} == {"phone", "tv"}


def test_the_device_attached_to_the_verb_wins_the_tie():
    assert nearest_to_verb("اربط الموبايل على التلفزيون") == "phone"
    assert nearest_to_verb("اربط التلفزيون بالموبايل") == "tv"


def test_nearest_to_verb_keeps_a_single_device_answer():
    assert nearest_to_verb("اربط بالتلفون") == "phone"
    assert nearest_to_verb("افتح يوتيوب") is None


def test_verb_position_is_found_after_folding():
    assert verb_index("اربط بالتلفون") == 0
    assert verb_index("طيب اربط الموبايل") == 1
    assert verb_index("افتح يوتيوب") is None


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("أندرويد", "اندرويد"),
        ("إندرويد", "اندرويد"),
        ("شاشة", "شاشه"),
        ("على", "علي"),
        ("تَلفون", "تلفون"),
        ("تـلفون", "تلفون"),
        ("١٢٣", "123"),
    ],
)
def test_normalization_folds_the_letters_he_types_interchangeably(raw, expected):
    assert normalize(raw) == expected


def test_tokens_drop_punctuation_and_keep_arabic():
    assert tokens("اربط بالتلفون؟") == ["اربط", "بالتلفون"]
    assert tokens("tv, please!") == ["tv", "please"]


def test_english_terms_are_matched_case_insensitively():
    assert device_of("open it on the LG")[0] == "tv"
    assert device_of("CONNECT THE PHONE")[0] == "phone"


def test_error_sentences_can_name_the_device_in_his_words():
    assert describe_device("phone") == "التلفون"
    assert describe_device("tv") == "التلفزيون"
    assert describe_device(None) == "الجهاز"


def test_a_custom_term_list_is_honoured():
    assert device_of("اربط اللمبة", phone_terms=("لمبه",), tv_terms=())[0] == "phone"


def test_pairing_verbs_are_ordinary_words_too():
    # «وصل» is in the verb list, but «وصلت البيت» must not be read as a pairing order.
    assert "وصل" in PAIRING_VERBS
    assert device_of("وصلت البيت") == (None, [])
