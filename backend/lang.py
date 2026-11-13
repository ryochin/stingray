"""Language detection and translation-need heuristics.

Centralizes language-aware decisions that used to be scattered across
`models`, `feeds`, `app`, `opml`, and `summarizer`. Add a new language by
registering a `LangProfile` entry in `PROFILES`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlparse


@dataclass(frozen=True)
class LangProfile:
  code: str
  name: str
  scripts: tuple[re.Pattern[str], ...] = ()
  tlds: tuple[str, ...] = ()
  # Scripts that must not appear in LLM output written in this language,
  # unless the source text already contains them.
  foreign_scripts: tuple[re.Pattern[str], ...] = ()
  # Extra instruction appended to LLM prompts that write in this language.
  script_rule: str = ""


# Hangul Jamo, Compatibility Jamo, Jamo Extended-A, Syllables, Jamo Extended-B,
# and the halfwidth forms.
_HANGUL_RE: re.Pattern[str] = re.compile(
  r"[\u1100-\u11FF\u3130-\u318F\uA960-\uA97F\uAC00-\uD7AF\uD7B0-\uD7FF\uFFA0-\uFFDC]"
)


PROFILES: dict[str, LangProfile] = {
  "ja": LangProfile(
    code="ja",
    name="Japanese",
    scripts=(re.compile(r"[\u3040-\u309F\u30A0-\u30FF]"),),
    tlds=(".jp",),
    # Small multilingual models occasionally drift into Korean mid-sentence
    # when writing Japanese, as the two share much of their grammar.
    foreign_scripts=(_HANGUL_RE,),
    script_rule=("Write Japanese text in kanji and kana only. Never use Korean Hangul characters."),
  ),
  # English is registered for naming only, not for detection: there is no
  # script or TLD that identifies English without also matching many other
  # languages. `display_name` needs this entry so the summarizer prompts read
  # "into English" rather than "into en"; `should_translate` reads the empty
  # `scripts`/`tlds` as "cannot detect this language".
  "en": LangProfile(code="en", name="English"),
}


def detect_lang_by_script(text: str) -> str | None:
  if not text:
    return None
  for code, profile in PROFILES.items():
    for pattern in profile.scripts:
      if pattern.search(text):
        return code
  return None


def detect_lang_by_tld(url: str | None) -> str | None:
  if not url:
    return None
  host = (urlparse(url).hostname or "").lower()
  if not host:
    return None
  for code, profile in PROFILES.items():
    for tld in profile.tlds:
      if host.endswith(tld):
        return code
  return None


def normalize_lang_code(raw: str | None) -> str | None:
  """Normalize a BCP47 tag to a two-letter code, e.g. `en-US` -> `en`."""
  if not raw:
    return None
  code = raw.split("-")[0].strip().lower()
  return code if len(code) == 2 else None


def should_translate(source_lang: str | None, native_lang: str) -> bool:
  """Decide whether a feed in `source_lang` needs translating into `native_lang`.

  When the source language is unknown, fall back on whether the native
  language is detectable at all:

  | source | native | result                                    |
  |--------|--------|-------------------------------------------|
  | `ja`   | `en`   | translate                                 |
  | `en`   | `en`   | skip                                      |
  | `None` | `ja`   | translate (kana/`.jp` would have matched) |
  | `None` | `en`   | skip (English is undetectable)            |
  | `None` | `fr`   | skip (unregistered)                       |

  The asymmetry is deliberate. Assuming "foreign" for an undetectable native
  language burns the LLM on every article of every untagged feed forever,
  while the opposite mistake costs one toggle in the feeds view.
  """
  if source_lang is not None:
    return source_lang != native_lang
  profile = PROFILES.get(native_lang)
  return bool(profile and (profile.scripts or profile.tlds))


def display_name(lang_code: str) -> str:
  # Unregistered codes fall through as-is rather than forcing English,
  # so that e.g. native_lang="fr" does not silently produce English output.
  profile = PROFILES.get(lang_code)
  return profile.name if profile else lang_code


def script_rule(lang_code: str) -> str:
  """Return the extra prompt instruction for writing in `lang_code`, or ""."""
  profile = PROFILES.get(lang_code)
  return profile.script_rule if profile else ""


def foreign_script_leak(output: str, source: str, lang_code: str) -> bool:
  """Whether `output`, written in `lang_code`, contains a script foreign to it.

  A script that already appears in `source` is allowed, so that quoting or
  translating text that legitimately contains it is not flagged.
  """
  profile = PROFILES.get(lang_code)
  if profile is None:
    return False
  return any(
    pattern.search(output) and not pattern.search(source) for pattern in profile.foreign_scripts
  )
