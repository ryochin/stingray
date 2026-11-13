"""Tests for backend/lang.py — pure language-detection heuristics."""

from __future__ import annotations

import pytest

import lang


class TestDetectByScript:
  # The Japanese samples are the subject under test, not placeholders: detection
  # keys off the script itself, so ASCII text would void every case here.
  def test_hiragana(self):
    assert lang.detect_lang_by_script("これはテスト") == "ja"

  def test_katakana(self):
    assert lang.detect_lang_by_script("テスト") == "ja"

  def test_kanji_only_not_detected(self):
    # Kanji alone is ambiguous (shared with zh); profile only registers kana.
    assert lang.detect_lang_by_script("朝日新聞") is None

  def test_english_not_detected(self):
    assert lang.detect_lang_by_script("Hello world") is None

  def test_empty(self):
    assert lang.detect_lang_by_script("") is None

  def test_mixed_with_kana_detected(self):
    # Kana alongside latin → ja. (Kanji-only "速報" would NOT match — only kana in profile.)
    assert lang.detect_lang_by_script("Breaking: ニュース") == "ja"


class TestDetectByTld:
  @pytest.mark.parametrize(
    "url",
    [
      "https://example.jp/rss",
      "https://www.asahi.com.jp/",  # .jp suffix wins even with .com in middle
      "http://sub.domain.co.jp/feed",
    ],
  )
  def test_jp_tld(self, url: str):
    assert lang.detect_lang_by_tld(url) == "ja"

  def test_com_not_ja(self):
    assert lang.detect_lang_by_tld("https://example.com") is None

  def test_none_url(self):
    assert lang.detect_lang_by_tld(None) is None

  def test_empty_string(self):
    assert lang.detect_lang_by_tld("") is None

  def test_no_host(self):
    assert lang.detect_lang_by_tld("not-a-url") is None


class TestNormalize:
  @pytest.mark.parametrize(
    "raw,expected",
    [
      ("en", "en"),
      ("EN", "en"),
      ("en-US", "en"),
      ("ja-JP", "ja"),
    ],
  )
  def test_normalize_basic(self, raw: str, expected: str):
    assert lang.normalize_lang_code(raw) == expected

  def test_underscore_not_split(self):
    # Underscore is not a BCP47 separator; whole token exceeds 2 chars → None.
    assert lang.normalize_lang_code("ja_JP") is None

  def test_non_two_letter_returns_none(self):
    assert lang.normalize_lang_code("eng") is None
    assert lang.normalize_lang_code("x") is None

  def test_empty_and_none(self):
    assert lang.normalize_lang_code(None) is None
    assert lang.normalize_lang_code("") is None


class TestShouldTranslate:
  def test_unknown_source_translates_for_detectable_native(self):
    # Japanese is script-detectable, so "not detected" implies "not Japanese".
    assert lang.should_translate(None, "ja") is True

  def test_unknown_source_skips_for_undetectable_native(self):
    # English has no script or TLD of its own; an untagged feed must not be
    # assumed foreign, or every such feed would be translated forever.
    assert lang.should_translate(None, "en") is False

  def test_unknown_source_skips_for_unregistered_native(self):
    assert lang.should_translate(None, "fr") is False

  def test_same_as_native_does_not_translate(self):
    assert lang.should_translate("ja", "ja") is False
    assert lang.should_translate("en", "en") is False

  def test_different_from_native_translates(self):
    assert lang.should_translate("en", "ja") is True
    assert lang.should_translate("ja", "en") is True


class TestDisplayName:
  def test_known_code(self):
    assert lang.display_name("ja") == "Japanese"
    assert lang.display_name("en") == "English"

  def test_unknown_code_returns_as_is(self):
    # Must not silently force "English" for unregistered codes; otherwise
    # native_lang="fr" would produce English output in summarizer prompts.
    assert lang.display_name("fr") == "fr"
    assert lang.display_name("zh") == "zh"


class TestForeignScriptLeak:
  # Hangul is the subject under test: Japanese output must not contain it.
  def test_hangul_in_japanese_output_leaks(self):
    assert lang.foreign_script_leak("理由は 아니다", "isn't the reason", "ja") is True

  @pytest.mark.parametrize(
    "char",
    ["\u1100", "\u3131", "\ua960", "\uac00", "\ud7a3", "\ud7b0", "\uffa1", "\uffdc"],
  )
  def test_every_hangul_block_leaks(self, char: str):
    assert lang.foreign_script_leak(f"理由{char}", "reason", "ja") is True

  def test_hangul_in_source_allows_another_hangul_block(self):
    # Halfwidth Hangul in the source still marks the article as Korean-bearing.
    assert lang.foreign_script_leak("서울", "\uffa1", "ja") is False

  def test_hangul_already_in_source_is_allowed(self):
    assert lang.foreign_script_leak("서울のデザイン", "서울 design students", "ja") is False

  def test_clean_japanese_output_does_not_leak(self):
    assert lang.foreign_script_leak("理由ではない", "isn't the reason", "ja") is False

  def test_language_without_foreign_scripts_never_leaks(self):
    assert lang.foreign_script_leak("아니다", "x", "en") is False
    assert lang.foreign_script_leak("아니다", "x", "fr") is False


class TestScriptRule:
  def test_japanese_forbids_hangul(self):
    assert "Hangul" in lang.script_rule("ja")

  def test_other_languages_have_no_rule(self):
    assert lang.script_rule("en") == ""
    assert lang.script_rule("fr") == ""
