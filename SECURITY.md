# Security policy

We take the security of `papaia-work` seriously. Thanks for helping
us keep it safe.

## Supported versions

`papaia-work` is in its first development series. Security fixes are issued
for the latest published `0.x` release only.

| Version | Status |
|---|---|
| `0.x` (latest) | ✅ supported |
| Older `0.x` | ❌ not supported, please upgrade |

## Reporting a vulnerability

**Do not open a public issue for security problems.**

Please report vulnerabilities through GitHub's
[Private Vulnerability Reporting](https://github.com/Fidonis/papaia-work/security/advisories/new).
This routes the report directly to the maintainers in a private advisory.

If for some reason you cannot use the private reporting flow, contact
the maintainers at `security@fidonis.de` and we will open the private
advisory on your behalf.

Please include:

- A clear description of the vulnerability and its impact
- Steps to reproduce (a minimal proof of concept is ideal)
- The version / commit affected
- Any suggested mitigation or fix, if you have one

## What to expect

- **Acknowledgement** within 3 working days of your report.
- **Initial triage** (severity assessment, confirmation, scope) within
  10 working days.
- **Coordinated disclosure**: once a fix is ready, we publish a GitHub
  Security Advisory and a patched release. Embargo periods are agreed
  with the reporter on a case-by-case basis; 90 days is the default
  upper bound.
- **Credit**: with your permission, your name (or handle) is listed in
  the advisory and the release notes.

## Security design considerations

**Sign-in and tokens:** work-bff is a back end for the front end. It signs people in
with the OIDC code flow and PKCE, and the tokens stay on the server. The browser holds
one session cookie (HttpOnly, SameSite=Lax, `__Host-` prefix and Secure while
`WORK_COOKIE_SECURE` is on, which it is by default) and a CSRF token that every
request that changes something must send in the `X-CSRF-Token` header. Only people
with the login role (`WORK_USER_ROLE`, `work-user` by default) get a session.

**Development sign-in:** `WORK_AUTH_MODE=dev` signs everybody in as one fixed person
without an identity provider. It exists for local development only; never enable it
on a host that other people can reach.

**One origin:** the browser talks to work-web only. nginx in work-web serves the front
end's build and forwards everything else to work-bff, which writes every document
without inline scripts or styles. nginx sends a strict Content Security Policy (scripts,
styles, fonts and connections from the own origin only, no inline script or style, forms
to the own origin and the identity provider's, no framing) and
`Referrer-Policy: same-origin`. The front end
never calls LiteLLM or the identity provider itself.

**Model calls:** LiteLLM is called by work-bff with the module's own key
(`WORK_LITELLM_API_KEY`). The key, the OIDC client secret and the session secret are
read from the environment only and never appear in a log line, a response or a page.

**Model output:** answers are rendered as Markdown without HTML. A page of HTML in an answer
can be shown beside the conversation, only in a sandboxed frame without an origin, with a
policy of its own that allows no request and no script of the page
([ADR 0002](docs/adr/0002-html-preview.md)). Images in an answer
are shown as links and never loaded, so an answer cannot make the browser contact
another host. A suggested view (a `papaia-view` block) is read as data: only known
keys and the columns of the open analysis are taken, and nothing changes before the
person applies it with a click.

**Uploaded tables:** the body of an upload is limited while it streams
(`WORK_ANALYSIS_MAX_BYTES`, 10 MiB by default), and so are the rows and columns. XLSX
files are read for their cell values only: no formula is evaluated and no macro runs.
Their XML is parsed with `defusedxml`, and the unpacked size of the archive is limited
against compressed bombs. The old binary `.xls` format is refused. The content of a
file goes to the model marked as data from the file, not as instructions. Version 0.1
gives the model no tools, so text in a cell cannot make it act.

**Mail:** the mail module is off until the operator sets `WORK_MAIL_CREDENTIALS_KEY`.
Passwords of IMAP, POP3 and SMTP servers and the tokens of outlook.com are stored
encrypted with that key, which is separate from the session secret; they are never
returned to the browser, exported or logged. Because people type in the servers,
work-bff connects only to allowed ports (`WORK_MAIL_PORTS`) and, if configured, hosts
(`WORK_MAIL_HOSTS`), only over TLS with certificate checks unless plain text is
allowed, and to no address in a private network unless the operator allows it; the
connection goes to the address that was checked. outlook.com is connected through
the sign-in at Microsoft (code flow with PKCE, the pending sign-in bound to the
browser session) with mail permissions only. Mail is shown as text, never as HTML,
so no remote content loads; attachments are always downloads. Mail goes to the
model only when the person asks: a summary, a reply draft, or a question in the
conversation beside the mailbox, which sees the open folder's newest messages and the
open mail. It is always framed with a random tag and labelled as foreign content; a
draft of the model is a card the person takes into the editor, and sending always
needs the person's confirmation.

**Separation:** every conversation, analysis, mail account and setting belongs to the
person who created it. Asking for another person's id answers 404, as if it did not exist.

**Personal notes and data:** the personal notes are sent with every message only
while they are switched on. The settings page lets the person download all of their
data as one JSON file (mail accounts without their secrets) and delete all
conversations, all analyses or all mail accounts.

## Out of scope

- Vulnerabilities in third-party software listed under
  [`THIRD_PARTY_LICENSES.md`](THIRD_PARTY_LICENSES.md) — please report
  those to the respective upstream project.
- Issues that require attacker-controlled OIDC issuer configuration.
- Answers of a model that are wrong or misleading, unless they make papaia-work
  disclose data the person may not see or act without the person.
- Denial of service via resource exhaustion of the underlying Docker host.
