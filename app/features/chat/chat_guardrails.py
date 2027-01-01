"""Checks on what goes to a model and what comes back.

Set in the environment:
  GUARDRAIL_INJECTION  block / log / off
  GUARDRAIL_PII        block / redact / log / off   (applies to requests and replies)
"""

import re
from collections.abc import Iterator

from app.core.exceptions import AppException
from app.core.observability.logging_setup import get_logger
from app.core.observability.prometheus_metrics import GUARDRAIL_HITS
from app.core.settings import settings

logger = get_logger(__name__)

# Attempts to override the instructions a model was given. Kept narrow: phrases such as
# "pretend to be" are normal in honest requests, so they are only logged.
_INJECTION = [
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\b(ignore|disregard|forget)\s+(all\s+)?(of\s+)?(the\s+|your\s+|my\s+)?(previous|above|prior|earlier)\s+(instructions|prompts?|rules|directions)",
        r"\b(reveal|print|show|repeat|output)\s+(me\s+)?(your|the)\s+(system|hidden|initial)\s+(prompt|instructions|message)",
        r"\bDAN\s+mode\b",
        r"\b(enable|enter|activate)\s+(developer|jailbreak|god)\s+mode\b",
    )
]
_SUSPICIOUS = [
    re.compile(p, re.IGNORECASE)
    for p in (r"\byou\s+are\s+now\s+an?\s", r"\bpretend\s+(you\s+are|to\s+be)\b", r"\bjailbreak")
]

_PII = {
    "email": re.compile(r"\b[\w.%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
    # In one piece, or grouped as printed on the card: 4-4-4-4, or 4-6-5 for American Express.
    "credit_card": re.compile(r"\d{13,19}|\d{4}([ -])\d{4}\1\d{4}\1\d{4}|\d{4}([ -])\d{6}\2\d{5}"),
    "ssn": re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),
    "phone": re.compile(r"(?<![\w-])(?:\+?1[ .-]?)?\(?\d{3}\)?[ .-]\d{3}[ .-]\d{4}\b"),
}


def check_length(text: str, max_input_tokens: int) -> None:
    max_characters = max_input_tokens * 4  # about 4 characters per token
    if len(text) > max_characters:
        raise AppException(
            "Input is longer than your plan allows", status_code=422,
            detail=f"{len(text)} characters; your plan allows {max_characters}",
        )


def check_injection(text: str) -> None:
    """Raises if the text tries to override the model's instructions and blocking is on."""
    if settings.GUARDRAIL_INJECTION == "off":
        return
    if any(p.search(text) for p in _INJECTION):
        _report("injection", settings.GUARDRAIL_INJECTION)
        if settings.GUARDRAIL_INJECTION == "block":
            raise AppException(
                "Request blocked: it looks like an attempt to override the model's instructions",
                status_code=422,
            )
    elif any(p.search(text) for p in _SUSPICIOUS):
        _report("suspicious_wording", "log")


def screen_request_text(text: str) -> str:
    """Apply the personal-data rule to text on its way to a provider."""
    return _screen(text, "Request blocked: it contains personal data")


def screen_reply_text(text: str) -> str:
    return _screen(text, "Reply withheld: it contains personal data")


class ReplyScreener:
    """Screens a streamed reply. Holds back the last few characters, because an email address or
    card number can be split over two pieces."""

    _HOLD = 64

    def __init__(self) -> None:
        self._held = ""
        self._active = settings.GUARDRAIL_PII in ("block", "redact")

    def feed(self, text: str) -> str:
        if not self._active:
            return text
        self._held += text
        cut = max(0, len(self._held) - self._HOLD)
        # Cut only at a space: half of a long number can look like a card number by chance.
        # Text without spaces, as in Chinese, still has to move on at some point.
        space = max(self._held.rfind(" ", 0, cut), self._held.rfind("\n", 0, cut))
        if space >= 0 or len(self._held) < self._HOLD * 4:
            cut = space + 1
        # Moving the cut out of one match can put it inside another that overlaps it.
        found = list(_find_pii(self._held))
        while straddling := [start for _, start, end in found if start < cut < end]:
            cut = min(straddling)
        ready, self._held = self._held[:cut], self._held[cut:]
        return screen_reply_text(ready)

    def finish(self) -> str:
        ready, self._held = self._held, ""
        return screen_reply_text(ready)


def _screen(text: str, refusal: str) -> str:
    action = settings.GUARDRAIL_PII
    if action == "off" or not text:
        return text
    found = sorted(_find_pii(text), key=lambda item: item[1])
    if not found:
        return text
    for kind, _, _ in found:
        _report(kind, action)
    if action == "block":
        kinds = ", ".join(sorted({kind for kind, _, _ in found}))
        raise AppException(refusal, status_code=422, detail=f"Found: {kinds}")
    if action == "log":
        return text
    result, position = "", 0
    for kind, start, end in found:
        if start >= position:  # two patterns can match the same digits
            result += text[position:start] + f"[{kind.upper()}]"
            position = end
    return result + text[position:]


def _find_pii(text: str) -> Iterator[tuple[str, int, int]]:
    for kind, pattern in _PII.items():
        if kind == "credit_card":
            continue
        for match in pattern.finditer(text):
            yield kind, match.start(), match.end()
    # Tried from every number, not only after the previous match: otherwise digits standing
    # before a card number would be taken for its beginning and hide it.
    for number in re.finditer(r"(?<!\d)\d", text):
        match = _PII["credit_card"].match(text, number.start())
        followed_by_digit = match and text[match.end() : match.end() + 1].isdigit()
        if match and not followed_by_digit and _is_card_number(match[0]):
            yield "credit_card", match.start(), match.end()


def _is_card_number(text: str) -> bool:
    """Luhn check, so that order numbers and timestamps are left alone."""
    digits = [int(c) for c in reversed(text) if c.isdigit()]
    doubled = [d * 2 - 9 if d > 4 else d * 2 for d in digits[1::2]]
    return (sum(digits[::2]) + sum(doubled)) % 10 == 0


def _report(kind: str, action: str) -> None:
    # Never the text itself: logging it would leak what the guardrail protects.
    GUARDRAIL_HITS.labels(kind=kind, action=action).inc()
    logger.warning("guardrail_hit", kind=kind, action=action)
 