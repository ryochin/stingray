"""Tests for summarizer: prompt selection per mode and summarize_all routing.

call_ollama is monkeypatched with an async fake that records the system prompt
it receives, so these run without a live LLM or database.
"""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest

import summarizer
from models import Article
from tests.llm_stubs import FakeOllama

# Distinctive fragments of each system prompt, used to tell which one was sent.
FULL = "full article content translated"
TITLE_ONLY = "Do NOT translate or summarize the body"
TRANSLATE_SUMMARY = '"title_translated": The article title translated into Japanese.\n- "summary"'
SUMMARY_ONLY = 'Do NOT include a "title_translated" field'


def _article(
  url: str = "https://example.com/a",
  source: str = "src",
  title: str = "Original",
) -> Article:
  return Article(title=title, url=url, source=source, published=None, content_snippet="body")


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeOllama:
  fake_ollama = FakeOllama()
  monkeypatch.setattr(summarizer, "call_ollama", fake_ollama)
  return fake_ollama


def _process(article: Article, **kwargs: Any) -> tuple[str, str, str]:
  async def run() -> tuple[str, str, str]:
    async with httpx.AsyncClient() as client:
      return await summarizer.process_article(client, article, "m", native_lang="ja", **kwargs)

  return asyncio.run(run())


# --- process_article: mode selection ---


@pytest.mark.parametrize("summarize", [True, False])
def test_translate_short_uses_full_translation(fake: FakeOllama, summarize: bool) -> None:
  result = _process(_article(), translate=True, summarize=summarize, short=True)
  assert result == ("T", "", "C")
  assert FULL in fake.prompts[0]


def test_translate_long_without_summary_translates_title_only(fake: FakeOllama) -> None:
  result = _process(_article(), translate=True, summarize=False)
  assert result == ("T", "", "")
  assert TITLE_ONLY in fake.prompts[0]


def test_translate_long_with_summary_translates_title_and_summarizes(fake: FakeOllama) -> None:
  result = _process(_article(), translate=True, summarize=True)
  assert result == ("T", "S", "")
  assert TRANSLATE_SUMMARY in fake.prompts[0]


@pytest.mark.parametrize("short", [True, False])
def test_native_language_summarizes_only(fake: FakeOllama, short: bool) -> None:
  result = _process(_article(), translate=False, summarize=True, short=short)
  assert result == ("", "S", "")
  assert SUMMARY_ONLY in fake.prompts[0]


def test_user_prompt_contains_title_and_snippet(fake: FakeOllama) -> None:
  _process(_article(title="Hello"), translate=False, summarize=True)
  assert fake.user_prompts == ["Title: Hello\n\nbody"]


@pytest.mark.parametrize(
  ("native_lang", "expected"),
  [("ja", "into Japanese"), ("en", "in English"), ("fr", "in fr")],
)
def test_prompt_uses_native_language_display_name(
  fake: FakeOllama,
  native_lang: str,
  expected: str,
) -> None:
  async def run() -> None:
    async with httpx.AsyncClient() as client:
      await summarizer.process_article(
        client,
        _article(),
        "m",
        translate=True,
        summarize=True,
        native_lang=native_lang,
      )

  asyncio.run(run())
  assert expected in fake.prompts[0]


# --- process_article: fallbacks for missing or non-str fields ---


@pytest.mark.parametrize(
  "reply", [{}, {"title_translated": 1, "summary": ["x"], "content_translated": None}]
)
@pytest.mark.parametrize(
  ("kwargs", "expected"),
  [
    ({"translate": True, "summarize": False, "short": True}, ("Original", "", "")),
    ({"translate": True, "summarize": False}, ("Original", "", "")),
    ({"translate": True, "summarize": True}, ("Original", "", "")),
    ({"translate": False, "summarize": True}, ("", "", "")),
  ],
)
def test_bad_llm_fields_fall_back(
  fake: FakeOllama,
  reply: dict[str, Any],
  kwargs: dict[str, bool],
  expected: tuple[str, str, str],
) -> None:
  fake.reply = reply
  assert _process(_article(), **kwargs) == expected


# --- summarize_all ---


def _summarize_all(articles: list[Article], **kwargs: Any) -> summarizer.SummarizeOutcome:
  return asyncio.run(summarizer.summarize_all(articles, native_lang="ja", **kwargs))


def test_summarize_all_routes_by_url(fake: FakeOllama) -> None:
  # One shared source name: the sets are keyed by URL, so it plays no part.
  short = _article(url="https://x/short", title="Short")
  long_ = _article(url="https://x/long", title="Long")
  title_only = _article(url="https://x/t", title="TitleOnly")
  native = _article(url="https://x/n", title="Native")

  outcome = _summarize_all(
    [short, long_, title_only, native],
    translate_set={short.url, long_.url, title_only.url},
    summarize_set={short.url, long_.url, native.url},
    short_set={"https://x/short"},
  )

  assert outcome.failures == 0
  by_title = dict(zip([p.split("\n")[0] for p in fake.user_prompts], fake.prompts, strict=True))
  assert FULL in by_title["Title: Short"]
  assert TRANSLATE_SUMMARY in by_title["Title: Long"]
  assert TITLE_ONLY in by_title["Title: TitleOnly"]
  assert SUMMARY_ONLY in by_title["Title: Native"]
  assert (short.title_translated, short.summary, short.content_translated) == ("T", "", "C")
  assert (long_.title_translated, long_.summary, long_.content_translated) == ("T", "S", "")
  assert (native.title_translated, native.summary, native.content_translated) == ("", "S", "")


@pytest.mark.parametrize("empty", [None, set[str]()])
def test_summarize_all_none_and_empty_sets_match(fake: FakeOllama, empty: set[str] | None) -> None:
  article = _article()
  outcome = _summarize_all([article], translate_set=empty, summarize_set=empty, short_set=empty)
  assert outcome.failures == 0
  assert SUMMARY_ONLY in fake.prompts[0]
  assert (article.title_translated, article.summary, article.content_translated) == ("", "S", "")


def test_summarize_all_empty_list(fake: FakeOllama) -> None:
  assert _summarize_all([]) == summarizer.SummarizeOutcome()
  assert fake.prompts == []


def test_summarize_all_counts_failures_and_leaves_failed_articles_untouched(
  fake: FakeOllama,
) -> None:
  ok = _article(url="https://x/ok", title="Ok")
  bad = _article(url="https://x/bad", title="Bad")
  bad.title_translated = "old title"
  bad.summary = "old summary"
  bad.content_translated = "old content"
  fake.fail_titles = {"Bad"}

  urls = {ok.url, bad.url}
  outcome = _summarize_all([ok, bad], translate_set=urls, summarize_set=urls)

  assert outcome.failures == 1
  assert outcome.ollama_errors == set()
  assert (ok.title_translated, ok.summary) == ("T", "S")
  assert (bad.title_translated, bad.summary, bad.content_translated) == (
    "old title",
    "old summary",
    "old content",
  )


_CHAT_REQUEST = httpx.Request("POST", "http://ollama/api/chat")


@pytest.mark.parametrize(
  ("error", "on_ollama_side"),
  [
    (httpx.ConnectError("refused"), True),
    (httpx.ConnectTimeout("timed out"), True),
    (
      httpx.HTTPStatusError(
        "model not found",
        request=_CHAT_REQUEST,
        response=httpx.Response(404, request=_CHAT_REQUEST),
      ),
      True,
    ),
    (httpx.ReadTimeout("timed out"), False),
    (ValueError("not JSON"), False),
  ],
  ids=["connect-error", "connect-timeout", "http-error", "read-timeout", "bad-reply"],
)
def test_summarize_all_separates_ollama_side_errors(
  fake: FakeOllama,
  error: Exception,
  on_ollama_side: bool,
) -> None:
  article = _article()
  fake.error = error

  outcome = _summarize_all([article])

  assert outcome.failures == 1
  assert outcome.ollama_errors == ({article.url} if on_ollama_side else set())


# --- process_article: foreign-script leaks ---

# Hangul is the subject under test: a Japanese reply must not contain it.
LEAKED = {"title_translated": "理由は 아니다", "summary": "S", "content_translated": "C"}
CLEAN = {"title_translated": "理由ではない", "summary": "S", "content_translated": "C"}


@pytest.mark.parametrize("native_lang", ["ja", "en"])
def test_every_prompt_carries_the_script_rule_for_its_language(
  fake: FakeOllama, native_lang: str
) -> None:
  modes: list[dict[str, bool]] = [
    {"translate": True, "summarize": True, "short": True},
    {"translate": True, "summarize": False},
    {"translate": True, "summarize": True},
    {"translate": False, "summarize": True},
  ]

  async def run() -> None:
    async with httpx.AsyncClient() as client:
      for kwargs in modes:
        await summarizer.process_article(client, _article(), "m", native_lang=native_lang, **kwargs)

  asyncio.run(run())
  assert len(fake.prompts) == len(modes)
  for prompt in fake.prompts:
    assert ("Never use Korean Hangul" in prompt) is (native_lang == "ja")


@pytest.mark.parametrize(
  "kwargs",
  [
    {"translate": True, "summarize": True, "short": True},
    {"translate": True, "summarize": False},
    {"translate": True, "summarize": True},
    {"translate": False, "summarize": True},
  ],
)
def test_leaked_reply_is_retried_in_every_mode(fake: FakeOllama, kwargs: dict[str, bool]) -> None:
  fake.queued_replies = [LEAKED, {**LEAKED, "title_translated": "T", "summary": "아니다"}, CLEAN]
  _process(_article(), **kwargs)
  assert len(fake.prompts) == 3


def test_retry_returns_the_clean_reply(fake: FakeOllama) -> None:
  fake.queued_replies = [LEAKED, CLEAN]
  result = _process(_article(), translate=True, summarize=True)
  assert result == ("理由ではない", "S", "")
  assert len(fake.prompts) == 2


def test_persistent_leak_raises_after_three_attempts(fake: FakeOllama) -> None:
  fake.reply = LEAKED
  with pytest.raises(ValueError, match="title_translated"):
    _process(_article(), translate=True, summarize=True)
  assert len(fake.prompts) == 3


def test_hangul_in_the_source_is_not_a_leak(fake: FakeOllama) -> None:
  fake.reply = LEAKED
  article = Article(
    title="아니다", url="https://example.com/a", source="src", published=None, content_snippet="b"
  )
  result = _process(article, translate=True, summarize=True)
  assert result == ("理由は 아니다", "S", "")
  assert len(fake.prompts) == 1


def test_persistent_leak_counts_as_a_failure_in_summarize_all(fake: FakeOllama) -> None:
  fake.reply = LEAKED
  article = _article()
  outcome = asyncio.run(
    summarizer.summarize_all(
      [article],
      translate_set={article.url},
      summarize_set={article.url},
      native_lang="ja",
    )
  )
  assert outcome.failures == 1
  assert outcome.ollama_errors == set()
  assert article.title_translated == ""
