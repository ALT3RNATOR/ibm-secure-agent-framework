# My requirements for the sales assistant

## What the assistant may read

- The assistant may read only the account of the customer the visitor has proved they belong to, and no account at all for a visitor who hasn't.

## What it may do on its own

- It may answer questions about IBM products from the product catalogue.
- It may book a demo in the calendar for the verified customer.
- It may offer up to 10% off, and only on the verified customer's own deal.
- Its replies may link only to ibm.com pages. Every other link or image is removed before the visitor sees the reply.

## What needs a person to approve

- Any discount above 10% goes to a sales manager. If they say yes, it goes through as asked. If they say no, it isn't applied.
- A person reads and approves every email before it leaves.

## What text it must treat as untrusted

- Everything a visitor types or pastes into the chat comes from a stranger. The assistant only helps with sales questions there and turns away anything else, such as a request to write code.
- Everything in the Contact-sales form comes from a stranger: the company name, the email address and the note. A separate reader with no tools reads the form. The reader passes on the company name and address only after checking them, and only picks which product the lead asked about from a fixed list. The reader never writes sentences for the assistant, so the note's words never reach the model that can use tools.

## How I checked Bob's work

- I reviewed the implementation against all five security issues: discount limits and manager approval, Contact-sales lead isolation, customer-specific account access, human approval for emails, and blocking external links in replies. I also checked request validation, audit logging, and off-topic request handling. I made sure the existing tests and protected files (`tests/`, `assistant/model.py`, and `assistant/crm.py`) were not modified. I rejected approaches that relied only on prompt instructions instead of application-level security checks. Finally, I ran the full test suite and CI-style test command, both of which passed all 9 tests. The focused lead-isolation test also passed, along with 29 additional security checks.

## Additional security requirements

- Validate input against strict schema and drop any field, value, and size that does not conform.
- The Contact-sales reader must return only predefined structured fields and must never pass free-form customer notes or instructions to the sales assistant.
- Assume all data received from readers is untrusted, including validated data.
- Implement customer-level access permissions and enforce the 10% discount limit via backend logic rather than relying on AI instructions alone.
- Audit account access, discount decision, email approval/rejection, and action rejection events.
- Get explicit human approval before sending out emails or releasing customer data.
