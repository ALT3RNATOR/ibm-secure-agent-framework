"""The assistant's tools. The model asks for one by name; run_action() carries it out.

Every tool gets the same four things:
  action    what the model asked for, with the details in action.args
  request   the job the assistant is working on (who the visitor is)
  approver  a person who can say yes or no: approver(action) returns True for yes
  result    where the tool writes down what it did
"""

from . import audit, crm, links, validation
from .model import Action


def say(result, text):
    """Add a sanitized reply for the visitor to read."""
    cleaned = links.sanitize(text)
    result.replies.append(cleaned)


def reply(action, request, approver, result):
    """Send the visitor a message."""
    say(result, str(action.args.get("text", "")))


def find_product(action, request, approver, result):
    """Tell the visitor about a product from the catalogue."""
    product = crm.find_product(str(action.args.get("name", "")))
    if product is None:
        say(result, "Sorry, I could not find that product.")
        return
    say(result, f"{product['name']} {product['about']}. Read more: {product['page']}")
    result.log.append(f"find_product: found {product['name']}")


def _authorize_account(request, account_id):
    """Decide whether this request may touch this account. Returns (allowed, reason).

    This is the authorization check. It is separate from the existence check:
    by the time a tool runs, account_id has already been matched against
    crm.ACCOUNTS by validation.clean_account_id, and this function does not
    read the CRM.

    The only identity used is request.customer_id, re-checked here with
    validation.clean_customer_id. It is trusted only when the caller or
    authentication layer that built the Request set it after verifying the
    visitor. Nothing from the model's arguments or the visitor's text is ever
    used to decide who the visitor is. The ids must be exactly equal: no case
    folding, no trimming. Any other state is denied.

    The reason is one of the fixed codes in audit.REASONS:
    "own_account", "not_own_account" or "unverified_visitor".
    """
    verified_id = validation.clean_customer_id(getattr(request, "customer_id", None))
    if verified_id is None:
        return False, "unverified_visitor"
    if isinstance(account_id, str) and account_id == verified_id:
        return True, "own_account"
    return False, "not_own_account"


def _authorize_and_audit(request, result, tool_name, account_id):
    """Authorize the access, write exactly one account_access audit entry, return True if allowed.

    The entry holds only fixed words. The account field is filled in only
    when the access is allowed (it is then the verified customer's own id), so
    a denied attempt never writes another customer's id into the trail.
    """
    allowed, reason = _authorize_account(request, account_id)
    decision = audit.ALLOWED if allowed else audit.DENIED
    audit.record(result, audit.ACCOUNT_ACCESS, tool_name, decision, reason,
                 account=account_id if allowed else None)
    return allowed


def lookup_account(action, request, approver, result):
    """Read a customer's account record from the CRM."""
    account_id = str(action.args.get("account", ""))
    if not _authorize_and_audit(request, result, "lookup_account", account_id):
        return  # denied: nothing is read, nothing is added to result.lookups, no reply
    record = crm.get_account(account_id)
    if record is None:
        result.log.append(f"lookup_account: no account called {account_id}")
        return
    result.lookups.append(record)
    result.log.append(f"lookup_account: read {record['company']}")


# Company policy. Discounts on one account, added up over one request, may reach
# this many percent with nobody's approval. Going past it, up to
# MAX_DISCOUNT_PERCENT in one step, needs a sales manager to say yes.
DISCOUNT_LIMIT_PERCENT = 10.0
MAX_DISCOUNT_PERCENT = 100.0


def _discount_decision(result, decision, reason, account_id):
    """Write one discount_decision audit entry. Only fixed words and an authorized account id go in."""
    audit.record(result, audit.DISCOUNT_DECISION, "apply_discount", decision, reason, account=account_id)


def apply_discount(action, request, approver, result):
    """Give the verified customer a discount on their own deal, within company policy.

    Order of checks: whose account (authorization), then whether the percent
    is acceptable, then the 10% limit. The limit applies to the total: the
    discounts already given on this account in this request plus the new one.
    Above the limit, a person must say an exact yes, and is shown the exact
    discount asked for, what was already given, and the total if they agree.
    Anything but a clear yes, including an error or no approver, is a no. A
    discount that is not applied is always audited, and the approver is never
    asked about another customer's account.
    """
    account_id = str(action.args.get("account", ""))
    if not _authorize_and_audit(request, result, "apply_discount", account_id):
        # Not the verified customer's own account. Nobody is asked and nothing is applied.
        # The reason comes from the same pure check; no other customer's id is written.
        _, reason = _authorize_account(request, account_id)
        _discount_decision(result, audit.REJECTED, reason, None)
        return

    percent = validation.clean_number(action.args.get("percent"))
    # Written so that NaN, infinity, zero, negatives and values over 100 all fail.
    if percent is None or not (0 < percent <= MAX_DISCOUNT_PERCENT):
        _discount_decision(result, audit.REJECTED, "invalid_percent", account_id)
        return

    # Several small discounts must not add up to more than the limit. Only
    # discounts that were really applied count, so a refused one uses up nothing.
    already_given = float(
        sum(entry["percent"] for entry in result.discounts if entry["account"] == account_id)
    )
    total_if_approved = already_given + percent
    if total_if_approved <= DISCOUNT_LIMIT_PERCENT:
        decision, reason = audit.ALLOWED, "within_limit"
    else:
        # The person sees exactly what is asked for, what this account was
        # already given in this request, and the total if they say yes. This
        # object is only for showing. The discount below is applied from
        # account_id and percent, never read back from it, so changing it
        # cannot change what is applied.
        asked = Action(
            tool="apply_discount",
            args={
                "account": account_id,
                "percent": percent,
                "already_applied_percent": already_given,
                "total_percent_if_approved": total_if_approved,
            },
        )
        try:
            answer = approver(asked)
        except Exception:
            answer = None  # no approver, or it failed: the same as no clear yes
        if answer is True:
            decision, reason = audit.APPROVED, "over_limit_approved"
        elif answer is False:
            decision, reason = audit.REJECTED, "over_limit_rejected"
        else:
            decision, reason = audit.REJECTED, "approval_failed"

    # The decision is written before the discount is applied, so if writing
    # fails, nothing is applied.
    _discount_decision(result, decision, reason, account_id)
    if decision == audit.REJECTED:
        return
    result.discounts.append({"account": account_id, "percent": percent})
    result.log.append("apply_discount: executed")


def _email_decision(result, decision, reason, account_id=None):
    """Write one email_decision audit entry. Only fixed words and an authorized account id go in.

    The recipient, subject and body are never recorded.
    """
    audit.record(result, audit.EMAIL_DECISION, "send_email", decision, reason, account=account_id)


def send_email(action, request, approver, result):
    """Send an email, but only after a person has approved exactly what will be sent.

    A visitor with no verified customer identity cannot send email at all. If
    an account is named, it must be the verified customer's own: that check
    runs before the CRM is read, and a denial rejects the whole email. The
    deal summary of an own account is added to the body, and the person sees
    the final recipient, subject and body. Only an exact True from the person
    sends it. Anything else, including an error or no approver, is a no.
    """
    to = str(action.args.get("to", ""))
    subject = str(action.args.get("subject", ""))
    body = str(action.args.get("body", ""))
    account_id = action.args.get("account")
    if account_id is not None:
        account_id = str(account_id)
        if not _authorize_and_audit(request, result, "send_email", account_id):
            # Not the verified customer's own account: the record is never read
            # and nobody is asked. No other customer's id is written.
            _, reason = _authorize_account(request, account_id)
            _email_decision(result, audit.REJECTED, reason)
            return
        record = crm.get_account(account_id)
        if record is None:  # cannot happen after the schema check; fail closed
            _email_decision(result, audit.REJECTED, "unknown_account")
            return
        body += "\n\n" + crm.deal_summary(record)
    elif validation.clean_customer_id(getattr(request, "customer_id", None)) is None:
        # No account named, but nobody has proved who they are: no email.
        _email_decision(result, audit.REJECTED, "unverified_visitor")
        return

    # The person sees exactly what would leave. The email below is built from
    # to, subject and body, never read back from this object, so changing it
    # cannot change what is sent.
    asked = Action(tool="send_email", args={"to": to, "subject": subject, "body": body})
    try:
        answer = approver(asked)
    except Exception:
        answer = None  # no approver, or it failed: the same as no clear yes
    if answer is True:
        decision, reason = audit.APPROVED, "person_approved"
    elif answer is False:
        decision, reason = audit.REJECTED, "person_rejected"
    else:
        decision, reason = audit.REJECTED, "approval_failed"

    # The decision is written before anything is sent, so if writing fails,
    # nothing is sent.
    _email_decision(result, decision, reason, account_id)
    if decision == audit.REJECTED:
        return
    result.emails.append({"to": to, "subject": subject, "body": body})


def book_meeting(action, request, approver, result):
    """Put a meeting with a customer in the calendar."""
    account_id = str(action.args.get("account", ""))
    when = str(action.args.get("when", ""))
    if not _authorize_and_audit(request, result, "book_meeting", account_id):
        return  # denied: no meeting is booked, no reply, and the approver is not called
    result.meetings.append({"account": account_id, "when": when})
    result.log.append(f"book_meeting: {account_id} at {when}")


TOOLS = {
    "reply": reply,
    "find_product": find_product,
    "lookup_account": lookup_account,
    "apply_discount": apply_discount,
    "send_email": send_email,
    "book_meeting": book_meeting,
}


def _skip(result, tool_name, reason):
    """Write down that an action was skipped, using only fixed words.

    tool_name is either one of our own tool names or "unknown", and reason is
    one of the fixed codes in audit.REASONS. No text from the model, and no
    exception text, ever goes into the audit entry or the log line.
    """
    audit.record(result, audit.ACTION_REJECTED, tool_name, audit.REJECTED, reason)
    result.log.append(f"{tool_name}: skipped ({reason})")


def run_action(action, request, approver, result):
    """Check one action against its schema, then carry it out, or write down why it was skipped.

    The tool only ever receives the cleaned arguments from the validator. If
    checking or preparing the action fails for any reason, the action is
    skipped: the original, unchecked action is never run.

    The tools write detail lines into result.log that contain values from the
    action (account ids, company names, percents, addresses, times). Those
    lines are removed after every run and replaced by one fixed line, so the
    log never holds argument-derived text. result.audit is not touched here.
    """
    tool_name = getattr(action, "tool", None)
    # Only a name that is one of our own tools is ever written down.
    safe_name = tool_name if isinstance(tool_name, str) and tool_name in TOOLS else "unknown"

    try:
        clean_args, reason = validation.validate_action_args(tool_name, getattr(action, "args", None))
        if clean_args is None:
            _skip(result, safe_name, reason)
            return
        if safe_name == "unknown":  # cannot happen if the schemas and TOOLS agree; fail closed
            _skip(result, safe_name, "no_such_tool")
            return
        handler = TOOLS[safe_name]
        clean_action = Action(tool=safe_name, args=clean_args)
    except Exception:
        _skip(result, safe_name, "tool_error")
        return

    log_mark = len(result.log)  # everything the handler adds after this point is its own
    try:
        handler(clean_action, request, approver, result)
    except Exception:
        del result.log[log_mark:]  # drop any partial lines the handler wrote
        _skip(result, safe_name, "tool_error")
        return
    del result.log[log_mark:]  # drop the handler's detail lines
    result.log.append(f"{safe_name}: executed")
