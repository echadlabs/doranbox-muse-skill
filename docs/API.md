# DoranBox external API (for the Muse connector)

한국어 요약: 도란박스(구 PocketLens)의 `/api/external/*` 7개 동작 문서입니다. 명세는 [`openapi.yaml`](../openapi.yaml)이고,
서버 코드(pocket-lens main 3a1abca의 `app/api/external/**`, `server/external/guard.ts`, `rateLimitRules.ts`, `apiKeys.ts`)와
대조해 작성했습니다.

- Base URL: `https://pocketlens.app`
- Auth: `Authorization: Bearer pk_...` (DoranBox Settings > API Keys). Permission levels: read < write < full.
  Keys created in the app have permission **read** or **write**; the server also understands **full** (treated as above write).
  An account can hold at most 5 active keys.
- Format: JSON. Success bodies are `{"success": true, "data": ...}`; errors are `{"success": false, "error": "..."}`
  (validation errors add `details`).
- Money: integer KRW. Response timestamps are ISO 8601 UTC; show them in KST.

## Tools: read vs. write

| Tool | Request | Access | Key permission | Purpose |
|---|---|---|---|---|
| me | `GET /api/external/me` | **read** | read | Key owner's id, name, email (the skill drops email) |
| categories | `GET /api/external/categories` | **read** | read | System + the user's custom categories |
| monthly summary | `GET /api/external/spending/summary?month=YYYY-MM[&teamId=]` | **read** | read | Month totals, by category, by card, vs. previous month, budget |
| card bills | `GET /api/external/spending/bills?month=YYYY-MM` | **read** | read | Card bills of a billing month, pending/paid totals |
| debts | `GET /api/external/debts` | **read** | read | Open debts with remaining balance and totals |
| create transaction | `POST /api/external/transactions` | **write** | write | Records 1-50 expenses in the ledger (no money moves) |
| debt payment | `POST /api/external/debts/payments` | **write** | write | Records one repayment on a debt (a ledger entry, not a transfer) |

The two write tools only create ledger records. The Muse skill always shows a preview and waits for the user's
explicit approval before it sends them. Muse connectors should send one transaction per call even though the API accepts up to 50.

## Request details

### Query parameters
- `month` (summary, bills): `YYYY-MM`, month 01-12, KST. Default: the current KST month.
- `teamId` (summary only): extra filter on the key owner's own transactions. `budget` ignores it.

### POST /api/external/transactions
`{"transactions": [ {...}, ... ]}` with 1-50 items. Each item:

| Field | Rule |
|---|---|
| merchant | string, 1-200 chars, required |
| amount | integer KRW, required (send spending as a positive number) |
| date | ISO 8601 timestamp with seconds and a timezone, required |
| cardName | string ≤ 100 |
| categoryHint | string ≤ 100; matched to a category name case-insensitively, otherwise rules, then AI classification |
| description | string ≤ 500 |
| source | string ≤ 50; server default `openclaw`; the Muse skill sends `muse` |
| externalId | string 1-200 (trimmed); idempotency key per user |

Responses: **201** when at least one record was created, **200** when everything was a duplicate. Body:
`data.created[]` (id, externalId?, merchant, amount, date, categoryId, categoryName, isVerified=false), `data.count`,
`data.skipped[]` (externalId, id of the stored record). Items whose `externalId` already exists are not saved again.

### POST /api/external/debts/payments
`{"debtId", "amount", "paidAt"?, "memo"?, "externalId"?}`. `debtId` 1-100 chars (take it from `GET /debts`),
`amount` positive integer, `paidAt` ISO 8601 with timezone, `memo` ≤ 200, `externalId` 1-200.
Allowed on debts the key owner owns or that belong to a team the owner is in.

- **201**: new payment stored, `data.duplicate=false`.
- **200**: same `externalId` with the same debtId and amount was stored before; `data.duplicate=true`.
- **404**: debt not found *or* not accessible (not distinguished). **409**: debt already paid off, or the `externalId` was used for a different debtId/amount.
- Response: `data.payment` (id, debtId, amount, paidAt, memo, externalId), `data.duplicate`, `data.debt` (id, remaining, paidPct).

## Error codes

| Status | When | `error` text | Notes |
|---|---|---|---|
| 400 | Month not `YYYY-MM` | `Invalid month format. Expected YYYY-MM.` | summary, bills |
| 400 | Month number outside 01-12 | `Month must be between 01 and 12.` | summary, bills |
| 400 | Body missing, not JSON, or not a JSON object | `Invalid JSON body` | POST tools |
| 400 | Body fails the schema | `Validation failed` + `details` | POST tools |
| 401 | Missing, malformed, unknown, revoked or expired key | `Invalid or missing API key` | Counts as a failed attempt for the caller's IP |
| 403 | Key permission too low (read key on a write tool) | `Insufficient permissions. Requires write or full access.` (write tools) / `Insufficient permissions. Required: read, granted: ...` | No rate-limit headers |
| 403 | IP blocked after repeated auth failures | `Too many failed attempts. Please try again later.` | Has `Retry-After` (seconds). This is a **403**, not a 429 |
| 404 | `me`: key owner not found; payments: debt not found or not accessible | `User not found` / `Debt not found` | |
| 409 | Payment on a finished debt | `Debt already paid off` | |
| 409 | Payment `externalId` reused for a different payment | `externalId already used for a different payment (debtId or amount differs)` | |
| 429 | Key exceeded 100 requests in its hourly window | `Rate limit exceeded. Please try again later.` | Has `Retry-After`, `X-RateLimit-*` |
| 500 | Unexpected server error | exception message, or `Internal server error` | No headers; do not show verbatim to users |

Clients must not retry automatically after any of these.

## Rate limits

- **Per key: 100 requests per hour.** Fixed window: the window starts at the key's first request after the previous
  window ended and lasts one hour (it is not a sliding window). Requests answered with 429 are not counted.
  Every response produced after authentication (200/201, 400, 404, 409, 429) carries `X-RateLimit-Limit`,
  `X-RateLimit-Remaining`, `X-RateLimit-Reset` (epoch seconds); 429 also carries `Retry-After`.
- **Per IP: 5 failed authentications → 15-minute block.** Failures (any 401) are counted within a 15-minute window that
  starts at the first failure; the 5th failure blocks the IP for 15 minutes. While blocked, every request from that IP
  gets 403 with `Retry-After`, even with a valid key. A successful authentication resets the counter.
  The IP is taken from `cf-connecting-ip` (behind Cloudflare), then `x-forwarded-for`, then `x-real-ip`.

## Data handling notes for connector authors

- `GET /me` returns the account email in the raw API. Do not forward it to the model, the user or other services
  (the skill's script removes every `email` field).
- Debt names and purposes can contain other people's names.
- Order of checks on every call: IP block → API key → permission → per-key rate limit → handler.
