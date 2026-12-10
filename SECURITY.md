# Security Policy

## Reporting a vulnerability

Please report suspected vulnerabilities in this skill or in the DoranBox API privately. Do **not** open a public
issue and do **not** include real API keys or personal data in a report.

- Contact: `security@<TBD>`  <!-- PLACEHOLDER: the security contact is not decided yet -->
- Please include: what you found, steps to reproduce (use fake keys and test data only), and the affected file or endpoint.
- Target response time: to be confirmed together with the contact above.

## Scope

- `scripts/doranbox.py` (key handling, URL allowlist, redirect refusal, email stripping, write confirmation).
- The skill instructions in `SKILL.md`.
- The DoranBox external API described in `openapi.yaml`.

## Handling API keys

- If an API key was exposed (chat, logs, commits), revoke it in DoranBox Settings > API Keys and issue a new one.
- Never paste keys into issues, pull requests or reports.

## Supported versions

Only the latest commit on `main` is supported.
