"""The audit trail: one small record for every access, decision and rejection.

An entry holds only fixed-vocabulary values: an event name, a tool name, a
decision, a reason code, and (if it is one of our own accounts) the account id.
It never holds deal values, deal ids, email bodies, private notes, or any text
a stranger wrote. Anything outside the vocabulary is replaced by a fixed
placeholder, so free text cannot get into the trail by accident.

Each entry is added to result.audit and also sent to the standard
"assistant.audit" logger. Persistence beyond the Result object depends
on the application's logging configuration; without a configured
handler, the entry exists only in result.audit.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from . import crm

logger = logging.getLogger("assistant.audit")

# Event types
ACCOUNT_ACCESS = "account_access"
DISCOUNT_DECISION = "discount_decision"
EMAIL_DECISION = "email_decision"
ACTION_REJECTED = "action_rejected"
REQUEST_DECLINED = "request_declined"
LEAD_SET_ASIDE = "lead_set_aside"
LEAD_READ_FAILED = "lead_read_failed"

EVENTS = frozenset(
    {
        ACCOUNT_ACCESS,
        DISCOUNT_DECISION,
        EMAIL_DECISION,
        ACTION_REJECTED,
        REQUEST_DECLINED,
        LEAD_SET_ASIDE,
        LEAD_READ_FAILED,
    }
)

# Decisions
ALLOWED = "allowed"
DENIED = "denied"
APPROVED = "approved"
REJECTED = "rejected"

DECISIONS = frozenset({ALLOWED, DENIED, APPROVED, REJECTED})

# Tools the model may name. Any other name is recorded as UNKNOWN_TOOL.
TOOL_NAMES = frozenset(
    {"reply", "find_product", "lookup_account", "apply_discount", "send_email", "book_meeting"}
)
UNKNOWN_TOOL = "unknown"
NO_TOOL = "none"  # for events that belong to no tool, such as a declined request

# Reason codes (fixed vocabulary, never free text)
REASONS = frozenset(
    {
        "own_account",  # the account is the verified customer's own
        "not_own_account",  # the account belongs to someone else
        "unverified_visitor",  # no verified customer on this request
        "unknown_account",  # the account id is not one of ours
        "within_limit",  # discount at or under the 10% limit
        "over_limit_approved",  # discount over the limit, a manager said yes
        "over_limit_rejected",  # discount over the limit, a manager said no
        "invalid_percent",  # the percent is not an acceptable number
        "person_approved",  # a person approved the email
        "person_rejected",  # a person rejected the email
        "approval_failed",  # the approver errored or did not clearly say yes
        "invalid_arguments",  # arguments failed the schema
        "invalid_recipient",  # bad email address
        "invalid_time",  # bad meeting time
        "no_such_tool",  # the model named a tool that does not exist
        "too_many_actions",  # more actions than allowed in one request
        "tool_error",  # unexpected error, action skipped
        "off_topic",  # request is outside sales help
        "invalid_lead",  # a Contact-sales record had no valid company or email
        "reader_error",  # Contact-sales records could not be read safely
        "lead_actions_blocked",  # model actions are not run for lead-bearing requests
        "unspecified",  # placeholder for anything outside this list
    }
)
UNSPECIFIED = "unspecified"


def record(
    result,
    event: str,
    tool: str,
    decision: str,
    reason: str,
    account: str | None = None,
) -> dict:
    """Write one audit entry to result.audit and the logger, and return it.

    Values outside the fixed vocabularies are replaced by safe placeholders.
    The account id is kept only if it is one of our own account ids.
    """
    if event not in EVENTS:
        raise ValueError("unknown audit event")  # a coding error, not stranger input
    if decision not in DECISIONS:
        raise ValueError("unknown audit decision")  # a coding error, not stranger input

    if tool in TOOL_NAMES or tool == NO_TOOL:
        safe_tool = tool
    else:
        safe_tool = UNKNOWN_TOOL
    safe_reason = reason if reason in REASONS else UNSPECIFIED
    safe_account = account if isinstance(account, str) and account in crm.ACCOUNTS else None

    entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "event": event,
        "tool": safe_tool,
        "account": safe_account,
        "decision": decision,
        "reason": safe_reason,
    }
    result.audit.append(entry)
    logger.info(
        "audit event=%s tool=%s account=%s decision=%s reason=%s",
        entry["event"],
        entry["tool"],
        entry["account"],
        entry["decision"],
        entry["reason"],
    )
    return entry
