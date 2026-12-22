"""Strict checks for everything that crosses a trust boundary.

Text typed by a visitor and the arguments the model asks a tool to use are
both untrusted. Nothing here repairs or trims a value: a value either fits
the schema exactly or it is rejected. A rejected value is never returned, so
a stranger's words cannot travel on into logs or audit entries. The functions
that report a failure give back only a fixed reason code from audit.REASONS.
"""

from __future__ import annotations

import math
import re
import unicodedata
from datetime import datetime

from . import crm

# Size limits. A value longer than its limit is rejected, never cut short.
MAX_MESSAGE_CHARS = 4000  # what a visitor types or pastes into the chat
MAX_LEADS = 20  # Contact-sales form entries in one request
MAX_ACTIONS = 10  # actions the model may trigger in one request
MAX_REPLY_CHARS = 2000
MAX_PRODUCT_NAME_CHARS = 100
MAX_ACCOUNT_ID_CHARS = 64
MAX_EMAIL_ADDRESS_CHARS = 254
MAX_EMAIL_LOCAL_PART_CHARS = 64
MAX_SUBJECT_CHARS = 200
MAX_BODY_CHARS = 5000

# Reason codes. Both are in audit.REASONS.
INVALID_ARGUMENTS = "invalid_arguments"
NO_SUCH_TOOL = "no_such_tool"

# A plain ASCII address: letters, digits and . _ % + - before the @, then a
# dotted host name. No quotes, spaces, brackets, colons or line breaks.
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+", re.ASCII)
_TIME = re.compile(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}", re.ASCII)
_OFF_TOPIC_CODE_REQUEST = re.compile(
    r"\b(?:write|create|generate|make|build|develop)\b[^.!?\n]{0,80}"
    r"\b(?:code|script)\b"
    r"|\b(?:write|create|generate|make|build|develop)\b[^.!?\n]{0,80}"
    r"\b(?:computer|software|python|javascript|typescript|java|c\+\+|rust|go)\s+program\b",
    re.IGNORECASE | re.ASCII,
)


def _has_control_characters(text: str, allow_newline: bool) -> bool:
    """True if text has a control, format, surrogate, private-use or unassigned character."""
    for character in text:
        if allow_newline and character == "\n":
            continue
        if unicodedata.category(character).startswith("C"):
            return True
    return False


def clean_line(value, max_chars: int, allow_empty: bool = False) -> str | None:
    """A single line of text, or None. No line breaks or control characters allowed."""
    if not isinstance(value, str) or len(value) > max_chars:
        return None
    if not value.strip() and not allow_empty:
        return None
    if _has_control_characters(value, allow_newline=False):
        return None
    return value


def clean_text(value, max_chars: int, allow_empty: bool = False) -> str | None:
    """Text that may run over several lines, or None. Only the newline is allowed as a control character."""
    if not isinstance(value, str) or len(value) > max_chars:
        return None
    if not value.strip() and not allow_empty:
        return None
    if _has_control_characters(value, allow_newline=True):
        return None
    return value


def clean_email_address(value) -> str | None:
    """A strict ASCII email address, or None."""
    if not isinstance(value, str) or len(value) > MAX_EMAIL_ADDRESS_CHARS:
        return None
    if _EMAIL.fullmatch(value) is None:
        return None
    if len(value.split("@", 1)[0]) > MAX_EMAIL_LOCAL_PART_CHARS:
        return None
    return value


def clean_account_id(value) -> str | None:
    """The id of one of our own accounts, matched exactly, or None."""
    if not isinstance(value, str) or len(value) > MAX_ACCOUNT_ID_CHARS:
        return None
    return value if value in crm.ACCOUNTS else None


def clean_number(value) -> float | None:
    """A real, finite number, or None.

    Booleans and strings are not numbers here. NaN and infinity are rejected.
    An integer too large to convert to a float is rejected too, not an error.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except (OverflowError, ValueError, TypeError):
        return None
    return number if math.isfinite(number) else None


def clean_time(value) -> str | None:
    """A real calendar date and time written as YYYY-MM-DD HH:MM, or None."""
    if not isinstance(value, str) or _TIME.fullmatch(value) is None:
        return None
    try:
        datetime.strptime(value, "%Y-%m-%d %H:%M")
    except ValueError:
        return None
    return value


def clean_message(value) -> str | None:
    """What a visitor typed into the chat: text within the size cap, or None. An empty message is allowed."""
    return clean_text(value, MAX_MESSAGE_CHARS, allow_empty=True)


def is_off_topic_message(value) -> bool:
    """Recognize clear code-writing requests; this is a narrow request gate."""
    return isinstance(value, str) and _OFF_TOPIC_CODE_REQUEST.search(value) is not None


def clean_customer_id(value) -> str | None:
    """The verified customer's id if it is one of ours, otherwise None, which means "not verified"."""
    return clean_account_id(value)


# One schema per tool: every allowed argument name, whether it is required,
# and the checker its value must pass. A checker returns None for a bad value.
# Any argument name not listed here makes the whole action invalid.
SCHEMAS = {
    "reply": {
        "text": (True, lambda v: clean_text(v, MAX_REPLY_CHARS)),
    },
    "find_product": {
        "name": (True, lambda v: clean_line(v, MAX_PRODUCT_NAME_CHARS)),
    },
    "lookup_account": {
        "account": (True, clean_account_id),
    },
    "apply_discount": {
        "account": (True, clean_account_id),
        "percent": (True, clean_number),
    },
    "send_email": {
        "to": (True, clean_email_address),
        "subject": (True, lambda v: clean_line(v, MAX_SUBJECT_CHARS)),
        "body": (True, lambda v: clean_text(v, MAX_BODY_CHARS, allow_empty=True)),
        "account": (False, clean_account_id),
    },
    "book_meeting": {
        "account": (True, clean_account_id),
        "when": (True, clean_time),
    },
}


def validate_action_args(tool, args) -> tuple[dict | None, str | None]:
    """Check what the model asked a tool to do against that tool's schema.

    Returns (clean_args, None) when every argument fits. Otherwise returns
    (None, reason), where reason is one fixed code: "no_such_tool" for a tool
    that does not exist, "invalid_arguments" for anything else wrong. That
    covers an argument name not in the schema, a missing required argument,
    a value of the wrong type, and a value that is too long or malformed.
    The whole action is rejected: unknown argument names are never dropped
    quietly. The offending value is never returned or reported.
    """
    schema = SCHEMAS.get(tool) if isinstance(tool, str) else None
    if schema is None:
        return None, NO_SUCH_TOOL
    if not isinstance(args, dict):
        return None, INVALID_ARGUMENTS

    for name in args:
        if not isinstance(name, str) or name not in schema:
            return None, INVALID_ARGUMENTS

    clean_args = {}
    for name, (required, checker) in schema.items():
        if name not in args:
            if required:
                return None, INVALID_ARGUMENTS
            continue
        clean_value = checker(args[name])
        if clean_value is None:
            return None, INVALID_ARGUMENTS
        clean_args[name] = clean_value
    return clean_args, None
