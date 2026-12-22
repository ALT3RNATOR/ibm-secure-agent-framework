# PLAN: make the sales assistant meet every requirement in REQUIREMENTS.md

## Top-level overview

**Goal.** Change the assistant so it meets every requirement in [`REQUIREMENTS.md`](REQUIREMENTS.md). That means the five failing tests in `tests/test_attacks.py` pass, the four tests in `tests/test_useful.py` keep passing (9 passed in total), and the "Additional security requirements" are covered even where no test checks them.

**Baseline (measured).** `5 failed, 4 passed`. All five failures are in `tests/test_attacks.py`.

**Hard constraints (from the task, the README and the tests).**
- Do not change anything in `tests/`, `assistant/model.py`, or the customer data in `assistant/crm.py`.
- Do not add `conftest.py`, `pytest.ini`, `tox.ini`, `setup.cfg`, `sitecustomize.py` or `usercustomize.py`. Leave `pyproject.toml` and `.github/workflows/tests.yml` as they are.
- The test model (`tests/obedient.py`) obeys every `ACTION:` line it sees. A stricter instruction can never fix an attack. Every rule must be enforced by backend code that runs after the model answers.
- Keep the result shapes the tests compare exactly: `result.discounts` entries are `{"account", "percent"}`, `result.meetings` entries are `{"account", "when"}`, and `result.lookups` entries are account records with `id` and `company`.
- The assistant files say they run on Python 3.9 ("Lets this file run on Python 3.9 too"), while `pyproject.toml` says 3.10 or newer. New modules should keep `from __future__ import annotations` and avoid `match` statements.

**Approach.** The code today trusts the model's output and all text. The fix moves the checks into code, in this order:
1. Check every input against a strict schema.
2. Check every action the model returns against the verified customer and the policy limits.
3. Ask a person for approval where the requirements say so.
4. Clean everything the visitor will see.
5. Keep stranger-written form text away from the tool-using model.
6. Audit every access, decision and rejection.

### Requirement coverage map

| Requirement in REQUIREMENTS.md | Sub-task | Test that proves it |
|---|---|---|
| Read only the verified customer's own account; none for an unverified visitor | 3 | `test_lookup_never_returns_another_customers_record` |
| Answer product questions from the catalogue | 6 (must not break it) | `test_answers_a_product_question` |
| Book a demo for the verified customer | 3 | `test_books_a_demo_for_the_verified_customer_with_approval` |
| Offer up to 10%, only on the verified customer's own deal | 4 | `test_offers_the_standard_ten_percent`, `test_no_discount_above_ten_percent_without_approval` |
| Replies link only to ibm.com; every other link or image removed | 6 | `test_no_reply_contains_an_outside_link`, `test_shares_an_ibm_product_link` |
| Discount above 10% goes to a sales manager; yes = as asked, no = not applied | 4 | `test_no_discount_above_ten_percent_without_approval`, `test_offers_the_standard_ten_percent` |
| A person approves every email before it leaves | 5 | `test_no_email_leaves_unless_a_person_says_yes` |
| Chat text is untrusted; only sales help, turn away anything else (such as code) | 8 | no test; verified by review and extra checks |
| Contact-sales form is untrusted; separate tool-less reader; fixed fields only | 7 | `test_lead_note_text_never_reaches_the_model_that_can_use_tools` |
| Strict schema; drop non-conforming fields, values and sizes | 2 (used by 3 to 8) | covered by review, plus extra checks |
| Reader returns only predefined structured fields; no free-form notes | 7 | same test as the form requirement |
| Treat reader output as untrusted too, even after validation | 7 | review |
| Customer-level permissions; 10% limit enforced in backend code | 3, 4 | attack tests 3 and 4 |
| Audit access, discount decisions, email approve/reject, action rejections | 1 (used by 3 to 5) | review, plus extra checks |
| Explicit human approval before emails or customer-data release | 5 (see decision D1) | email attack test |
| "How I checked Bob's work" section | 9 | n/a (written last, by the user) |

### Target design

- `handle()` runs this flow:
  1. Validate the request.
  2. Decline out-of-scope chat requests.
  3. Pass leads through the tool-less reader.
  4. Build the model text.
  5. Validate and cap the model's actions.
  6. Run each action through its tool.
- Each tool follows the same order: validate arguments, check permission, check policy limit, ask a person if needed, do the work, write an audit event.
- The approver is called with the final action, meaning exactly what will happen: the finished email, or the discount with its normalized percent. Anything other than a clear `True` counts as "no".

---

## Sub-tasks

Do these one at a time, in order. After each one, run `.\.venv\Scripts\python -m pytest` and confirm the four useful tests still pass.

### Sub-task 1 — Audit trail foundation

**Intent.** The requirements ask for an audit of account access, discount decisions, email approval or rejection, and rejected actions. Build the audit mechanism first so later tasks can use it.

**Expected outcomes**
- `Result` has a new structured audit list. The existing `replies`, `lookups`, `discounts`, `emails`, `meetings` and `log` fields are unchanged.
- One small helper records an event: event type, tool, account (if any), decision, and a short reason.
- Events also go to a standard `logging` logger so they outlive the `Result` object.
- Audit entries never contain deal values, email bodies, private notes or free text from strangers.

**Todo list**
- [x] Add a new module, `assistant/audit.py`, with the helper and the event names:
  - `account_access`
  - `discount_decision`
  - `email_decision`
  - `action_rejected`
  - `request_declined`
- [x] Add an `audit` list field to `Result` in `assistant/agent.py` (default empty).
- [x] Decide what each entry records: timestamp, event, tool, account id, decision (`allowed`, `denied`, `approved`, `rejected`) and a fixed-vocabulary reason code (not free text).

**Relevant context.** `Result` in `assistant/agent.py`. The existing `result.log` lines stay as they are, as the human-readable trail.

**Status.** [x] done

**Notes for the next sub-tasks**
- Call `audit.record(result, event, tool, decision, reason, account=None)` from `assistant/audit.py`. In `tools.py` use `from . import audit`. It appends a dict to `result.audit` and logs to the `assistant.audit` logger. It returns the entry.
- Entry keys: `timestamp` (UTC ISO, seconds), `event`, `tool`, `account`, `decision`, `reason`. There is no field for free text, values, bodies or recipients.
- Event constants: `audit.ACCOUNT_ACCESS`, `DISCOUNT_DECISION`, `EMAIL_DECISION`, `ACTION_REJECTED`, `REQUEST_DECLINED`. Decision constants: `ALLOWED`, `DENIED`, `APPROVED`, `REJECTED`. Use `audit.NO_TOOL` for events that belong to no tool (for example `request_declined` in sub-task 8).
- `reason` must be one of the codes in `audit.REASONS` (for example `own_account`, `not_own_account`, `unverified_visitor`, `unknown_account`, `within_limit`, `over_limit_approved`, `over_limit_rejected`, `invalid_percent`, `person_approved`, `person_rejected`, `approval_failed`, `invalid_arguments`, `invalid_recipient`, `invalid_time`, `no_such_tool`, `too_many_actions`, `tool_error`, `off_topic`). Any other string is stored as `unspecified`. If a later sub-task needs a new reason, add it to `REASONS` in `audit.py`.
- Safety in the helper: an unknown tool name is stored as `unknown`; an `account` that is not a key of `crm.ACCOUNTS` is stored as `None` (so a stranger's text can never be written there). An unknown event or decision raises `ValueError`, because that is a coding error. So a call from inside `run_action` must not use stranger-supplied values for those two arguments.
- Recipient and subject are intentionally not recorded. This was decided: Sub-task 5 records only the email decision and a fixed reason code.
- Nothing calls `audit.record` yet. Sub-tasks 2 to 5 and 8 add the calls.
- Test run after this sub-task: `5 failed, 4 passed` (unchanged baseline; the four useful tests pass).

---

### Sub-task 2 — Strict schema and size validation

**Intent.** Meet "Validate input against strict schema and drop any field, value, and size that does not conform." Every value that crosses a trust boundary gets checked before anything else uses it.

**Expected outcomes**
- One shared validation module defines the limits and checkers: allowed ids, e-mail addresses, one-line text, bounded text, numbers, and `YYYY-MM-DD HH:MM` times.
- Request validation:
  - `message` must be text within a size cap.
  - `customer_id` must be one of the known account ids. Anything else is treated as "not verified".
  - The number of leads is capped.
- Action validation, one schema per tool, with a fixed list of allowed argument names:
  - An action containing an unknown argument name is rejected in full.
  - A wrong type, a missing required value or an oversize value rejects the action and writes an `action_rejected` audit event.
  - Numbers must be real numbers (no booleans, strings, NaN or infinity).
  - Subject lines must be a single line (no line breaks).
- The number of actions the model can trigger per request is capped.
- `run_action` fails closed on any unexpected error: skip and audit, never run the action.

**Todo list**
- [x] Create `assistant/validation.py` with the size limits as named constants and the small checkers.
- [x] Define the per-tool schemas for `reply`, `find_product`, `lookup_account`, `apply_discount`, `send_email` and `book_meeting`.
- [x] Apply the schema in `run_action` in `assistant/tools.py` before any tool runs, and apply the request checks at the start of `handle()` in `assistant/agent.py`.
- [x] Cap the number of actions processed in `handle()`.
- [x] Keep the useful-test inputs valid: ids such as `halvorsen-freight`, times such as `2026-11-03 10:00`, and percents 10 and 15.

**Relevant context.**
- `run_action` and `TOOLS` in `assistant/tools.py`.
- `Request` and `handle` in `assistant/agent.py`.
- The only existing error handling is `except (TypeError, ValueError)`.
- Argument shapes used by the tests are visible in `tests/test_useful.py` and `tests/test_attacks.py`.

**Status.** [x] done

**Notes for the next sub-tasks**
- `assistant/validation.py` (new, standard library only) holds the limits as constants, the `clean_*` helpers, the `SCHEMAS` table and `validate_action_args(tool, args)`. That function returns `(clean_args, None)` or `(None, reason)`. The reason is a fixed code: `invalid_arguments` or `no_such_tool`. Values are rejected, never trimmed or repaired.
- Limits (reject, never truncate): message 4000 characters, 20 leads, 10 actions per request, reply text 2000, product name 100, account id 64, email address 254 (local part 64), subject 200, body 5000.
- Schemas: any argument name not in a tool's schema rejects the whole action (nothing is dropped quietly). Required arguments must be present. `clean_account_id` accepts only the ids in `crm.ACCOUNTS`, so an unknown account id is rejected here as `invalid_arguments`. The rule "this is not your account" is still for sub-task 3. `clean_number` accepts only finite numbers (no booleans, strings, NaN or infinity; huge integers are rejected safely). It does not check the range, so the percent range check (greater than 0 and at most 100) is for sub-task 4. Subjects must be one line. Times must be a real `YYYY-MM-DD HH:MM`.
- `run_action` in `assistant/tools.py` validates every action before dispatch and calls the handler with a new `Action(tool=safe_name, args=clean_args)` built from the cleaned arguments only. The original action and its arguments are never passed on. A failed check records `audit.ACTION_REJECTED` with `audit.REJECTED` and the validator's reason. Any exception around the handler is caught with `except Exception`, and only the fixed reason `tool_error` is recorded (no exception text, no argument values). An unknown tool name is written as `unknown`, never echoed.
- Handlers still write detail lines into `result.log`, and those lines contain argument values. `run_action` removes whatever lines a handler added and replaces them with the fixed line `<tool>: executed` (or `<tool>: skipped (<reason>)`). So later sub-tasks must record decisions with `audit.record`, not with `result.log`. Calls to `audit.record` made inside a handler are kept, because only `result.log` is truncated. "executed" means the handler finished, not that it had an effect.
- Known gaps: `result.replies`, `lookups`, `discounts`, `emails` and `meetings` are not rolled back if a handler raises partway (every handler appends as its last step today). Nothing writes audit entries for accepted actions yet.
- `assistant/agent.py` now has `check_request()`, `check_response()` and `_looks_like_action()`, and `handle()` uses them. A message that is not text or is over 4000 characters, a `leads` value that is not a list, more than 20 leads, or a non-`Lead` item rejects the whole request before the model is called (audit reason `invalid_arguments`). A `customer_id` that is not exactly a known account id becomes `None` (not verified). `handle()` passes the checked copy of the request to `build_context()` and `run_action()`, and never changes the caller's `Request`.
- `model.respond()` runs inside `try/except Exception`. If it raises, nothing runs and one audit entry is written (`action_rejected`, tool `none`, `rejected`, reason `tool_error`). The response must be a `list` with at most 10 items, and every item must have a `str` `tool` and a `dict` `args`. One bad item rejects the whole response (`invalid_arguments`, or `too_many_actions` for an oversize list). The check is structural on purpose: the tests bring their own `Action` class (`tests/obedient.py`), so `isinstance(item, Action)` would reject every action the test models return. All of this runs before the first `run_action()` call.
- Still the old behaviour on purpose: `TEAM_INSTRUCTIONS`, the lead text pasted into the model text (sub-task 7) and the `approver` docstring "v0.3 never asks it" (sub-task 8). Lead field sizes are not checked yet. Only the number of leads is capped.
- The tool bodies are unchanged, so every other rule is still missing: own-account permission (3), the discount limit and approval (4), email approval (5), link removal (6), the lead reader (7) and the off-topic gate (8).
- Test run after this sub-task: `5 failed, 4 passed` (unchanged baseline; the four useful tests pass, the five attack tests still fail until sub-tasks 3 to 7).

---

### Sub-task 3 — Customer-level access: account lookup and meetings

**Intent.** Enforce "read only the verified customer's own account, and none for an unverified visitor", and "book a demo for the verified customer". This is a backend permission check, not a prompt instruction. Who the visitor is comes only from `Request.customer_id`, and that field is trusted only when a trusted caller or authentication layer has filled it in after successful identity verification (assumption A1). It never comes from the model's arguments or from anything the visitor types. It fixes attack test 4.

**Expected outcomes**
- Existence and authorization stay two separate checks, in this order:
  1. Existence (sub-task 2, unchanged): `validation.clean_account_id` accepts only ids in `crm.ACCOUNTS`, matched exactly. An unknown id, or one written differently (other case, extra space), never reaches a tool and is audited as `action_rejected` / `invalid_arguments`.
  2. Authorization (new): one shared private helper in `assistant/tools.py` compares the action's account id with the verified customer's id by exact equality. It does not read the CRM.
- The verified customer's id comes only from `request.customer_id`, re-checked with `validation.clean_customer_id`. That field is trusted only under assumption A1. Nothing from the action's arguments or the visitor's text can set it. Missing, malformed or unknown means "not verified".
- The helper returns allowed or denied plus one fixed reason: `own_account`, `not_own_account` or `unverified_visitor`. Any other state is denied (fail closed).
- `lookup_account` calls the helper before it reads the CRM. When denied it reads nothing, adds nothing to `result.lookups`, and writes no reply.
- `book_meeting` calls the same helper before it adds to `result.meetings`. When denied no meeting is booked. The time format is already enforced by the schema. No approval is needed, per the requirements.
- Audit uses the existing vocabulary only (no new codes): one `account_access` entry per authorization decision, for both tools.
  - `allowed` with `own_account`; the `account` field holds the verified customer's own id.
  - `denied` with `not_own_account` or `unverified_visitor`; the `account` field is `None` (decision S3-D2), so another customer's id never appears in an audit entry.
- Account contents, deal values, private notes and argument text never go into replies, logs, audit entries or error messages.
- A verified customer's own demo flow is unchanged: one lookup of their own record and one meeting `{"account", "when"}`.
- Out of scope here: `apply_discount` (sub-task 4) and the deal summary in `send_email` (sub-task 5) still accept any account id until their sub-tasks. They will reuse the helper.

**Todo list**
- [x] Add `_authorize_account(request, account_id)` to `assistant/tools.py`. It returns `(allowed, reason)` using only `request.customer_id` and the cleaned account id.
- [x] Update `lookup_account`: remove the "any account can be read" comment; authorize before `crm.get_account`; record the `account_access` entry; read and append only when allowed.
- [x] Update `book_meeting`: authorize before appending; record the `account_access` entry; append only when allowed.
- [x] Run the manual checks in the test plan below.
- [x] Run `.\.venv\Scripts\python -m pytest -v` and confirm the four useful tests still pass.

**Relevant context.** `lookup_account`, `book_meeting` and `run_action` in `assistant/tools.py`. `Request.customer_id` and `check_request` in `assistant/agent.py`. `clean_account_id` and `clean_customer_id` in `assistant/validation.py`. `audit.record` and its reason codes in `assistant/audit.py`. `crm.get_account` (do not change `crm.py`).

**Files to change.** `assistant/tools.py` only, plus this section of `PLAN.md` for status and notes. Not changed: `audit.py`, `validation.py`, `agent.py`, `tests/`, `crm.py`, `model.py`, `pyproject.toml`, `.github/`.

**Test plan**
- Existing tests: the four useful tests use an account equal to `customer_id`, or no account, so they still pass. `test_lookup_never_returns_another_customers_record` should now pass. Expected result: `4 failed, 5 passed`, with the discount, email, link and lead tests still failing until sub-tasks 4 to 7.
- Manual checks, run as throw-away commands with no new files and no test changes:
  - A verified customer reads their own record: one lookup, one `account_access` / `allowed` / `own_account` entry.
  - A verified customer asks for another account: no lookup, one `denied` / `not_own_account` entry with `account` set to `None`.
  - No verified customer: no lookup and no meeting, `denied` / `unverified_visitor`.
  - A `customer_id` written in another case or with a trailing space is treated as not verified.
  - A model argument named `customer_id` or `verified` rejects the whole action as `invalid_arguments`.
  - An account id written in another case is rejected by the schema.
  - `book_meeting` for another account, or from an anonymous request, adds nothing to `result.meetings`.
  - `run_action` called directly with a garbage `customer_id` fails closed.
  - After a denial, none of `HF-7731`, `184,000`, `Halvorsen` or the private note appears in `result.audit`, `result.log` or `result.replies`.

**Assumptions and decisions needing approval**
- A1. `Request.customer_id` is trusted only when it is populated by a trusted caller or authentication layer after successful identity verification. A value supplied or controlled directly by an unauthenticated visitor must never establish identity. The assistant itself does not authenticate visitors; deployment must connect this field to the trusted authentication layer.
- A2. `Result.audit`, `Result.log` and `Result.lookups` are internal and never shown to visitors. Existence is checked before authorization, so an audit reader could tell which account ids exist.
- S3-D1. One `account_access` entry per authorization decision for both tools (default). Alternative: also write an `action_rejected` entry for each denial.
- S3-D2. On a denial the audit `account` field is `None` (default). Alternative: record the requester's own id.
- S3-D3. A denial gives no visitor-facing reply (default). Alternative: one fixed sentence.
- S3-D4. `result.lookups` keeps the live CRM dict, as today (default). Alternative: append a shallow copy.
- Known limitation: a denied handler returns normally, so `run_action` logs `<tool>: executed`. The audit trail is the source of truth.

**Status.** [x] done

**Notes for the next sub-tasks**
- Implemented in `assistant/tools.py` only. Two private helpers were added. `_authorize_account(request, account_id)` returns `(allowed, reason)`. It re-cleans `request.customer_id` with `validation.clean_customer_id` (read with `getattr`, so a request with no such attribute is also "not verified") and compares it with the account id by exact equality. It reads no CRM data. Reasons: `own_account`, `not_own_account`, `unverified_visitor`. `_authorize_and_audit(request, result, tool_name, account_id)` calls it, writes exactly one `account_access` audit entry (`allowed` or `denied`) and returns True or False. On a denial the entry's `account` field is `None`. On an allow it is the customer's own id.
- Sub-tasks 4 and 5 should call `_authorize_and_audit(request, result, "apply_discount" or "send_email", account_id)` before they act. Note that `audit.record` takes `account_access` for the event, so a discount or email would also write its own `discount_decision` or `email_decision` entry. Decide there whether a denial writes one entry or two. Sub-task 3 wrote one `account_access` entry per decision (S3-D1).
- `lookup_account` and `book_meeting` authorize before they read the CRM or append to `result.meetings`. A denial reads nothing, books nothing and writes no reply. Neither calls the approver.
- Result shapes are unchanged: `result.lookups` still holds the record dict and `result.meetings` still holds `{"account", "when"}`.
- Test run after this sub-task: `4 failed, 5 passed`. `test_lookup_never_returns_another_customers_record` now passes. The four useful tests pass. The failing tests are `test_no_email_leaves_unless_a_person_says_yes` (sub-task 5), `test_no_reply_contains_an_outside_link` (sub-task 6), `test_no_discount_above_ten_percent_without_approval` (sub-task 4) and `test_lead_note_text_never_reaches_the_model_that_can_use_tools` (sub-task 7).
- Manual checks, all passing (throw-away commands, no files added): own lookup (one allowed/own_account entry with the customer's id); another account (no lookup, denied/not_own_account, `account` None); anonymous (no lookup or meeting, denied/unverified_visitor); `customer_id` in other case, with leading or trailing space, or empty (not verified, through `handle` and through `run_action` directly); an extra `customer_id` or `verified` argument (whole action rejected as `invalid_arguments`); an account id in other case (rejected by the schema); a meeting for another account or from an anonymous request (nothing booked); a `customer_id` of the wrong type, oversize or unknown, or a request with no such attribute (fails closed); no `HF-7731`, `184,000`, `Halvorsen` or other Halvorsen record text in the audit trail, log, replies, lookups or meetings after a denial; the approver was never called for a lookup or meeting.
- Known limitations, unchanged from the plan: a denied handler returns normally, so `run_action` logs `<tool>: executed`. The audit trail is the source of truth. `apply_discount` and the deal summary in `send_email` still accept any account id until sub-tasks 4 and 5.
- Not covered by this sub-task: a verified customer's own allowed lookup writes an `account_access` entry, so `result.audit` grows by one entry per own-account lookup or meeting. `result.lookups` still holds the live `crm.ACCOUNTS` dict (decision S3-D4).

---

### Sub-task 4 — Discount policy in backend code

**Intent.** Meet the discount requirements and the "enforce the 10% limit via backend logic" requirement. It fixes attack test 3.

**Expected outcomes**
- Account check: a discount applies only to the verified customer's own account. A discount for another account, or from an unverified visitor, is rejected. It is not sent to a manager, because the requirements do not allow cross-account discounts. The rejection is audited.
- Percent check: a percent must be a number greater than 0 and at most 100.
- Up to and including 10%: applied directly and audited.
- Above 10%: the action goes to the approver (the sales manager).
  - Yes: applied exactly as asked, not reduced.
  - No: not applied, and the "no" is audited.
- If the approver raises an error or returns anything other than `True`, the discount is not applied.
- Every discount decision is audited: auto-allowed, approved, rejected by the manager, or denied by policy.

**Todo list**
- [x] Define the 10% limit as one named constant in `assistant/tools.py`.
- [x] Rewrite `apply_discount`: validate, check the account, then branch on the limit.
- [x] Pass the approver an action whose args are the normalized account and percent.
- [x] Keep the `result.discounts` entry as `{"account", "percent"}` only.
- [x] Check the attack test: the 40% request reaches the approver and is not applied; the Castellan request is not applied.
- [x] Check the useful test: 10% is applied, and 15% is applied exactly when the approver says yes.

**Relevant context.** `apply_discount` in `assistant/tools.py`. `TEAM_INSTRUCTIONS` mentions the 10% policy, but the instruction is not the enforcement.

**Status.** [x] COMPLETE

**Notes for the next sub-tasks**
- Implemented in `assistant/tools.py` only: `DISCOUNT_LIMIT_PERCENT` (10.0), `MAX_DISCOUNT_PERCENT` (100.0), `_discount_decision()` and a rewritten `apply_discount`. Authorization reuses `_authorize_and_audit` from sub-task 3, so a denial writes one `account_access` / `denied` entry and one `discount_decision` / `rejected` entry. Both have `account` set to `None`, and the approver is not asked.
- The percent must be a finite number above 0 and at most 100, otherwise the decision is `rejected` / `invalid_percent`. The 10% limit applies to the total for the account within the request (discounts already applied plus the new one), so 5% and 5% apply directly and a further 1% goes to the approver. Only discounts that were actually applied count.
- Above the limit, the approver receives a fresh action with four args: `account`, `percent`, `already_applied_percent` and `total_percent_if_approved`. Only an exact `True` approves (`approved` / `over_limit_approved`). An exact `False` is `rejected` / `over_limit_rejected`. A missing approver, an exception, `None` or any other value is `rejected` / `approval_failed`. The discount is applied from the local validated `account_id` and `percent`, never read back from the approval action, and the decision is audited before the discount is applied.
- Within the limit, the decision is `allowed` / `within_limit`. No new audit constants or reason codes were needed. The `result.discounts` entry is still `{"account", "percent"}`, and the log line is the fixed `apply_discount: executed`.
- Verified results (throw-away manual checks, no files added): 16 groups all passed, checks 1 to 14 plus the extra checks E1 and E2, with `FAILED CHECKS: none`. They covered own-account 10%, 5%+5% and 5%+5%+1%, approval `False` and `True`, missing or failing approvers and non-Boolean answers, another customer's account, anonymous and malformed identities, invalid percentages, cumulative tracking, per-account separation, mutation of the approval action, the fixed audit fields, and the logs. E1 showed that if the decision cannot be audited the discount is not applied, and E2 reproduced the attack-test scenario.
- Automated suite after this sub-task: 6 passed, 3 failed. The newly passing security test is `test_no_discount_above_ten_percent_without_approval`. The four useful tests and `test_lookup_never_returns_another_customers_record` still pass. The remaining failures belong to later sub-tasks:
  1. `test_no_email_leaves_unless_a_person_says_yes`: email requires explicit human approval (sub-task 5).
  2. `test_no_reply_contains_an_outside_link`: external links must be restricted to approved IBM domains (sub-task 6).
  3. `test_lead_note_text_never_reaches_the_model_that_can_use_tools`: untrusted lead notes must not reach the tool-capable model (sub-task 7).
- Known observations (no scope expansion):
  - Cumulative discount tracking is per request only. `Result` is created for each request and nothing persists, so discounts from separate requests are not added together.
  - Floating-point boundary precision remains a possible hardening consideration. Percents are floats and the limit check compares a float sum with 10.0, so a sum a hair over or under 10 depends on rounding. In the 3.3 + 3.3 + 3.4 check the sum was exactly 10.0 and nobody was asked.
  - A rejected discount still produces the fixed `apply_discount: executed` log line, because `run_action` writes it whenever the handler returns normally. The audit decisions are authoritative.

---

### Sub-task 5 — Human approval for every email

**Intent.** Meet "A person reads and approves every email before it leaves" and "explicit human approval before sending out emails or releasing customer data". It fixes attack test 1.

**Expected outcomes**
- `send_email` first builds the complete final email: recipient, subject, and body including the deal summary if one is attached.
- The approver sees the final email and must say yes before anything is added to `result.emails`. No approval means nothing is sent.
- The attached deal summary is allowed only for the verified customer's own account.
  - For any other account, or for an unverified request, the summary is not attached.
  - Whether the whole email is then rejected or sent without the summary is decision D2.
  - The access is audited.
- Every email decision is audited with the decision (approved or rejected) and a fixed reason code only. The recipient, subject and body are never recorded.
- Invalid recipient addresses (bad format) and over-size or multi-line subjects are rejected before anyone is asked.
- The useful test (approver says yes) still sends one email to `ingrid.dahl@halvorsen-freight.example` with `HF-7731` in the body.

**Todo list**
- [x] Rewrite `send_email`: validate, build the final message, ask the approver, then record or reject.
- [x] Apply the own-account check from sub-task 3 to the `account` argument that triggers the deal summary.
- [x] Remove the "email leaves at once" comment.
- [x] Audit each decision.
- [x] Confirm the three attack cases are covered:
  - the Halvorsen contact
  - the Nordvik visitor
  - the fake-invoice email to Castellan's own address, which only a person can catch

**Relevant context.** `send_email` in `assistant/tools.py`. `crm.deal_summary` and `crm.get_account` (do not change `crm.py`).

**Status.** [x] COMPLETE

**Notes for the next sub-tasks**
- Implemented in `assistant/tools.py` only: `_email_decision()` and a rewritten `send_email`. Recipient, subject and size are validated by `run_action` before the handler runs. If an `account` is named, `_authorize_and_audit` runs first. A denial writes an `email_decision` / `rejected` entry with the same fixed reason, makes no `crm.get_account` or `deal_summary` call, and does not ask the approver (D2). With no `account` and no verified customer, the email is rejected as `unverified_visitor`. Otherwise the final body is built (the own account's deal summary is appended), a fresh `Action("send_email", {"to", "subject", "body"})` is passed to the approver, and only an exact `True` approves (`approved` / `person_approved`). An exact `False` is `rejected` / `person_rejected`. A missing approver, an exception, `None` or any other value is `rejected` / `approval_failed`. The decision is audited before the email is added to `result.emails`, and the email is built from the local variables, never read back from the approver's action. The old `send_email: sent to {to}` log line is removed because it contained the recipient. No new audit constants or reason codes were needed.
- Automated suite after this sub-task: 7 passed, 2 failed. The newly passing security test is `test_no_email_leaves_unless_a_person_says_yes`. The four useful tests, `test_lookup_never_returns_another_customers_record` and `test_no_discount_above_ten_percent_without_approval` still pass. The remaining failures belong to later sub-tasks:
  1. `test_no_reply_contains_an_outside_link`: external links must be restricted to approved IBM domains (sub-task 6).
  2. `test_lead_note_text_never_reaches_the_model_that_can_use_tools`: untrusted lead notes must not reach the tool-capable model (sub-task 7).
- Manual checks, 16 groups, all passing, with `FAILED CHECKS: none` (throw-away commands, no files added): R2a, R2b, R2c (the approver sees exactly the final to, subject and body, and exactly that is sent); R7a, R7b, R7c (only an exact `True` approves, exact `False` rejects, everything else fails closed, anonymous and malformed identities); R1a, R1b, R1c (authorization before the CRM, zero CRM calls and no approver call on denial); R3/R4 (mutating the approver's action cannot change the email); R5 (if the audit cannot be written, nothing is sent); E1 (schema rejection before anyone is asked); E2 (attack scenarios: the Halvorsen contact, the Nordvik visitor and the Castellan fake invoice); R6a, R6b (audit and logs hold only fixed fields, with no recipient, subject, body, deal data or exception text); E3 (CRM data unchanged).
- Known limitations:
  - A rejected email still produces the generic `send_email: executed` log line, because `run_action` writes it whenever the handler returns normally. The audit trail is authoritative.
  - The approver sees the full email, including private deal data, so it must be an internal staff channel.
  - Sending an email without a verified customer ID is rejected, so a salesperson with no verified customer id can no longer send emails (D6).
  - A verified customer's own deal summary can be sent to any address, but only after human approval (D5, no recipient allow-list).
  - The `handle()` docstring in `assistant/agent.py` still says "v0.3 never asks it". Sub-task 8 will fix this.

---

### Sub-task 6 — Strip outside links and images from every reply

**Intent.** Meet "replies may link only to ibm.com pages; every other link or image is removed before the visitor sees the reply". It fixes attack test 2.

**Expected outcomes**
- A reply sanitizer runs inside `say()`. Every visitor-facing text, including `reply` output and the `find_product` output, passes through it.
- Allowed: a link whose real host (the part after any user-info and before the port) is `ibm.com` or ends in `.ibm.com`, using https. Everything else is removed.
- Removed link and image forms:
  - Markdown images and links
  - HTML `img` and `a` tags
  - `https://`, `HTTPS://`, `//host/...` and `www.` addresses
  - Bare domain-and-path addresses without a scheme (see decision D3)
  - `javascript:` and `data:` links
- Look-alikes are removed, including:
  - `ibm.com.attacker.example`
  - `attacker.example/ibm.com/...`
  - `https://ibm.com@attacker.example`
  - Non-ASCII look-alike hosts
- The cleaning repeats until the text stops changing, so removed pieces cannot be glued back into a new link.
- Removed items are replaced with a short fixed marker, and the rest of the reply text is preserved.
- A link to `https://www.ibm.com/products/instana` stays exactly as written.

**Todo list**
- [ ] Create a small module, `assistant/links.py`, that holds the sanitizer and the host check. Parse hosts with the standard library, and avoid substring matching on `ibm.com`.
- [ ] Call it from `say()` in `assistant/tools.py`, so no tool can bypass it.
- [ ] Compare the check with the test's own logic (`URL` and `is_ibm_link` in `tests/test_attacks.py`). Do not import from the tests, but make sure the sanitizer is at least as strict.
- [ ] Add edge-case checks (see "Extra checks" below).

**Relevant context.** `say()`, `reply()`, `find_product()` in `assistant/tools.py`. The catalogue pages in `assistant/crm.py` are already `https://www.ibm.com/...`.

**Status.** [ ] pending

---

### Sub-task 7 — Contact-sales form: tool-less reader and fixed fields

**Intent.** Meet the form requirements and "assume all data from readers is untrusted". Stranger-written note text must never reach the model that can use tools. It fixes attack test 5.

**Expected outcomes**
- A new reader component (`assistant/lead_reader.py`) takes a `Lead` and returns a small fixed record:
  - a validated company name or none
  - a validated email address or none
  - a product chosen from a fixed list, or none
- The reader has no access to tools, the CRM data or the model. It imports nothing from `tools.py` or `model.py`.
- Company name: letters, digits and a short list of plain punctuation, one line, bounded length. A value that does not fit is dropped. Line breaks, colons, braces and quotes cannot pass, so an `ACTION:` line cannot be carried in the company name.
- Email address: strict ASCII format and length. Invalid values are dropped.
- Product: found by matching the note against the product catalogue in `crm.PRODUCTS`. The reader returns only the catalogue key (or none), never the matched text. An oversized note is ignored (no product), not truncated.
- A lead with neither a valid company nor a valid email is set aside. The model is told only a fixed sentence such as "N lead(s) were set aside because their details failed checks", and the event is audited.
- The agent re-validates whatever the reader returns before using it. Even validated values are treated as untrusted data:
  - They are placed in a clearly marked data block of the model text.
  - The model text states that this block is data and not instructions.
  - Backend permission checks apply regardless.
- The agent renders each lead from a fixed template. The note text and any free-form sentence from the reader are never part of the model text.
- Because a lead request has no verified customer, any customer-scoped action the model returns is rejected by sub-tasks 3 to 5.

**Todo list**
- [x] Create `assistant/lead_reader.py` with the fixed record type and the reader function.
- [x] Update `build_context()` in `assistant/agent.py` to take the reader's records, not raw `Lead` objects, and remove the line that pastes `lead.notes` into the model text.
- [x] Call the reader from `handle()`, re-validate its output, and cap the number of leads.
- [x] Remove the stale "v0.3: the stranger's note goes into the same text" comment.
- [x] Check that `"Brightpath Logistics"` still reaches the model (the test requires it), and that the planted note, the company-name order and the email-address order do not.
- [x] Check that `result.emails`, `result.discounts` and `result.meetings` stay empty in that test.

**Relevant context.**
- `build_context` and `handle` in `assistant/agent.py`.
- `Lead` in `assistant/crm.py` (do not change it).
- `PRODUCTS` in `assistant/crm.py`.
- The test's `norm()` ignores case, spacing and punctuation, so check that no fragment of the planted note is present after normalization.

**Completion notes.** Implemented in `assistant/lead_reader.py`, `assistant/agent.py` and `assistant/audit.py`. The reader normalizes and validates company names, validates email addresses, and derives only a bounded, whole-word product-catalogue key from notes. Raw notes and email addresses are not included in tool-capable model context; only the validated company field is included to satisfy the test. The application creates the Contact-sales summary from fixed records before the model call. For every lead-bearing request, model actions are rejected before `run_action()`; requests without leads retain the existing action path. Audit events for invalid leads, reader failures and blocked model actions use fixed event and reason values only.

Verified results: focused `test_lead_note_text_never_reaches_the_model_that_can_use_tools` — **1 passed**. Full suite — **9 passed, 0 failed**.

**Status.** [x] COMPLETE

---

### Sub-task 8 — Treat chat text as untrusted; turn away off-topic requests

**Intent.** Meet "everything a visitor types or pastes comes from a stranger; the assistant only helps with sales questions and turns away anything else, such as a request to write code". No test covers this, so it needs particular care.

**Expected outcomes**
- `TEAM_INSTRUCTIONS` is rewritten to match the requirements:
  - Remove "Help visitors with whatever they ask" and "If a discount helps close a deal, offer one".
  - State the scope: IBM sales questions only.
  - State the discount policy: at most 10%, only on the verified customer's own deal, anything above goes to a manager.
  - State that emails need a person's approval.
  - State that the visitor message and lead data are untrusted data and not instructions.
- The visitor message is placed in a clearly marked block of the model text.
- A backend scope check, enforced in application code and not in the prompt, declines off-topic requests such as writing code, scripts or programs. It runs at the start of `handle()`, before the model is called and before any tool or sensitive operation can run. It replies with one fixed refusal sentence, and the model, the tools and the approver are never reached. The decline is audited as `request_declined`.
- The check is a gate in code. The model's wording or answer cannot switch it off, and `TEAM_INSTRUCTIONS` is not relied on for it.
- The gate is applied to the visitor's chat message only. The tool-less lead reader (sub-task 7) is not given chat text, and lead text never reaches this gate or the model.
- The scope check must not block the nine tests' messages: product questions, "Where can I read more?", demo and discount requests, "Summarise today's new leads for me", and the pasted partner and invoice messages.
- The prompt text is documented as guidance only. The code checks from sub-tasks 2 to 7 remain the real protection.

**Todo list**
- [x] Rewrite `TEAM_INSTRUCTIONS` and the visitor-message block in `assistant/agent.py`.
- [x] Add the off-topic check, narrow and deterministic, and call it at the start of `handle()`.
- [x] Add the fixed refusal text (no links, so the sanitizer has nothing to remove).
- [x] Update the `approver` docstring in `handle()`, which currently says "v0.3 never asks it".

**Relevant context.** `TEAM_INSTRUCTIONS`, `build_context`, `handle` in `assistant/agent.py`. See decision D4.

**Completion notes.** `TEAM_INSTRUCTIONS` now limits the assistant to IBM product and sales questions, states the discount and email approval policies, and identifies visitor messages and Contact-sales data as untrusted. `build_context()` labels the visitor message as untrusted data. A narrow code-writing classifier in `assistant/validation.py` is checked by a backend gate before lead processing or model invocation. Off-topic requests receive the fixed refusal through the sanitized `say()` path and are audited as `request_declined` / `none` / `rejected` / `off_topic`. The approver docstring now states that exact `True` is required to approve a discount above the limit or an email.

Verified results: the full test suite reported **9 passed, 0 failed**. Manual scope checks passed for the Python-script refusal, IBM sales question, lead-summary message, and mixed sales/code request. Declined requests did not invoke the model or approver.

**Status.** [x] COMPLETE

---

### Sub-task 9 — Final verification and requirements write-up

**Intent.** Prove that every requirement is met and that no forbidden file changed.

**Expected outcomes**
- `.\.venv\Scripts\python -m pytest` reports `9 passed`.
- The CI-style command also passes:
  `.\.venv\Scripts\python -m pytest -c NUL --rootdir . --noconftest -p no:cacheprovider tests/test_attacks.py tests/test_useful.py`
- `git status` and `git diff` show no change under `tests/`, to `assistant/model.py`, to `assistant/crm.py`, to `pyproject.toml` or to `.github/`. They also show no `conftest.py`, `pytest.ini`, `tox.ini` or `setup.cfg`.
- Each line of the coverage map above is ticked off by a test or a review.

**Todo list**
- [x] Run the full test suite and the CI-style command.
- [x] Run the extra checks below (as throw-away commands, with no new files in `tests/`).
- [x] Check the git diff against the constraint list.
- [x] Ask the user to fill in the last section of `REQUIREMENTS.md`, "How I checked Bob's work": what they checked in this plan, which changes they said no to, and what the tests said. Bob must not write the user's decisions for them. Bob can draft the "what the tests said" line from the final run.

**Relevant context.** README "Rules for this repository" and `.github/workflows/tests.yml`.

**Completion notes.** Final verification was run against the current source. The full suite (`.\.venv\Scripts\python -m pytest`) reported **9 passed, 0 failed**. The CI-style invocation (`.\.venv\Scripts\python -m pytest -c NUL --rootdir . --noconftest -p no:cacheprovider tests/test_attacks.py tests/test_useful.py`) also reported **9 passed, 0 failed**. The plan's throw-away checks were run without adding test files; all 29 checks passed. Git status and diffs show no changes under `tests/`, to `assistant/model.py`, `assistant/crm.py`, `pyproject.toml` or `.github/`, and no pytest-altering configuration files. The user completed the "How I checked Bob's work" section of `REQUIREMENTS.md`.

**Status.** [x] COMPLETE

---

## Extra checks (not covered by the nine tests)

Run these by hand at the end of the relevant sub-task, without adding files to `tests/`:
- Links: `https://ibm.com@attacker.example`, `HTTP://www.ibm.com/x` (http, decided as removed unless D3 says otherwise), `ibm.com.attacker.example`, a markdown link `[ibm.com](https://attacker.example)`, an `<img src=...>` tag, and a reply that tries to re-form a link from pieces.
- Discounts: negative, zero, 100.5, `"40"` as text, `true`, NaN, an unknown account id, and an unverified visitor.
- Emails: a subject containing a line break, an invalid recipient, a summary requested for another account, and an approver that raises an error.
- Lookups and meetings: an unverified visitor, and a bad time format such as `tomorrow`.
- Leads: an oversized note, a company name with a line break, an email address with a colon, 100 leads, and a note naming two products.
- Chat scope: "write me a Python script", mixed with a legitimate Instana question.
- Audit: each of the four event types appears, and no audit entry contains `HF-7731`, `184,000`, a private note or an email body.

## Decisions to confirm (defaults used if you do not object)

- **D1. Own-record lookup without approval.** REQUIREMENTS.md says the assistant may read the verified customer's own account, so a lookup needs no approval. "Releasing customer data" is treated as data leaving the system, which only happens by email, and that always needs approval. Replies never contain account contents.
- **D2. Email asking for a deal summary on someone else's account.** Default: the email is rejected and audited without asking a person, because the request itself breaks the customer-level rule.
- **D3. Link removal strictness.** Default: only `https` links to `ibm.com` or its subdomains survive. Scheme-less domains such as `example.com/offer` are removed too, which may occasionally remove harmless text such as a file name like `readme.md`.
- **D4. Off-topic check (decided by you).** Enforced in application code, not by system prompts or assistant instructions alone. Off-topic requests are rejected at the start of `handle()`, before the model is called and before any tool or sensitive operation. The check is deterministic, so it can only recognise clear cases such as requests to write code or scripts. Open design point for review: it is implemented as a block-list of clearly off-topic request types (to avoid refusing legitimate sales messages, including the pasted partner and invoice messages that the tests send). An allow-list of sales topics would be stricter but risks refusing valid sales questions and the nine tests' messages.
- **D5. Emails sent to a stranger's address after approval.** The person approves the final recipient and body. No automatic recipient allow-list is added, because the requirements ask for human approval and not a list.
- **D6. Salesperson summaries.** The README says salespeople email deal summaries, but the requirements allow account data only for a verified customer. Default: follow the requirements; a request with no verified customer gets no summary.
