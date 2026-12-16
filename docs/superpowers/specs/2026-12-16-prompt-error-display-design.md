# Prompt error display — timeline error items

Date: 2026-12-16 · Status: approved direction (timeline-only, no header repeat)
Scope: provider/prompt failures shown in the home timeline as quiet, actioned error cards.

## Why

A failed prompt today only sets the header status subline: 12sp muted,
single-line, ellipsized (`activity_home.xml:55`), identical in tone to
"Idle"/"Working", and overwritten by the next status. The text is the raw
provider payload — the captured unauthenticated case (fixture
`spike/fixtures-bionic/prompt_unauth.json`) reads
`prompt error: Internal error: Provider request failed with HTTP 400: [{…"Missing
or invalid Authorization header."…}]`, truncated before the useful part.
There is no Retry, no Switch-model, and no way to act from it.

User call after seeing the mock: **one place only — the timeline.**
Top = state (Working / Idle / Stopped); timeline = result. A scrolled-up
reader finds the card via ↓ Latest, never via a repeated header error.

## What it looks like

```
‹  New session              ◯ 42%
Idle
─────────────────────────────────────
● Rate limited
The provider is busy — your message
didn't go through. Wait a moment,
then retry.
[ Retry ]
```

Same card shape per category; only label, guidance, and actions change:

```
● Limit reached                  [ Switch model ]
  This account hit its limit for
  this model. Switching usually helps.

● Not signed in                  [ Open terminal ] [ Retry ]
  The provider rejected your sign-in.
  Run `opencode auth login` in the
  terminal, then retry.

● Something went wrong           [ Retry ]
  <cleaned provider message>
  Details ›   (raw payload, collapsed)
```

Styling follows the existing timeline vocabulary (quiet/zen, no banner,
no dialog, no toast): clay-coloured label, ink body, monospace raw detail
on the existing detail background. Actions are quiet pill buttons,
≥44dp targets, disabled while a prompt is in flight.

## Approaches considered

1. **Timeline error item (chosen).** A failed prompt appends a persistent
   card where the reply should have been. Matches the shipped rule for
   failed writes/tasks ("errors stay expanded and loud", quieter here),
   survives scrolling and later statuses, and carries the actions.
2. **Tint the header subline only.** Cheapest, but still single-line,
   still gone on the next status, still no action. Rejected.
3. **Dialog or toast.** Interrupts the quiet UI and vanishes, leaving no
   record. Rejected.
4. **Banner strip under the header.** Persistent and glanceable, but
   repeats the header-state idea the user rejected and still lacks the
   in-conversation record. Rejected.

## How it works

### Classification — new pure helper `home/PromptError.java`

Input: the prompt error message exactly as the backend delivers it
today (`SamuraBackend.java` prompt error consumer →
`onStatus("prompt error: " + message)` + `onPromptFinished(session, message)`;
dead-handle path → reason `"acp not running"`). Text-only classification
in v1; the JSON-RPC `errorName` (`provider.invalid-request` in the unauth
fixture) is not plumbed through `BackendListener` and is deferred.

Categories, matched case-insensitively against the raw message
(precedence: unauthenticated → limit → rate-limited → generic):

| Kind | Signals | Label | Guidance (builder may polish wording, keep meaning) |
|---|---|---|---|
| `UNAUTHENTICATED` | `401`, `unauthorized`, `unauthenticated`, `invalid api key`, `missing or invalid authorization`, `authentication` | Not signed in | The provider rejected your sign-in. Run `opencode auth login` in the terminal, then retry. |
| `LIMIT` | `insufficient_quota`, `limit reached`, `quota exceeded`, `exceeded your current quota`, `usage limit`, `billing` | Limit reached | This account hit its limit for this model. Switching models usually helps. |
| `RATE_LIMITED` | `429`, `rate limit`, `too many requests`, `resource_exhausted` | Rate limited | The provider is busy — your message didn't go through. Wait a moment, then retry. |
| `GENERIC` | anything else, null/empty | Something went wrong | The cleaned provider message (below). |

Card body by kind (builder-check resolution): categorized kinds show
their **guidance text** as the body (per the mocks above) followed by
the cleaned provider line appended in muted text when it adds
information (non-empty and not a restatement of the guidance); Details
shows the verbatim raw payload whenever it differs from what is shown
(body + appended line) — i.e. essentially always for categorized kinds,
and only the raw when there was no cleaning. `GENERIC` shows the
cleaned message alone. `PromptError` exposes `label(kind)`,
`guidance(kind)`, and `clean(raw)`; the HomeActivity error holder
composes the visible body from guidance + cleaned line.

Cleaning (`PromptError.clean(raw)`), so the body never shows the wrapper:

- Strip a leading `prompt error:`, then `Internal error:`, then
  `Provider request failed with HTTP <code>:`.
- If the remainder contains a JSON object/array, parse it and take the
  first nested `message` string (the unauth payload nests it two levels
  down); fall back to a regex `"message"\s*:\s*"…"` extraction, then to
  the raw remainder.
- Collapse whitespace; cap at 240 chars (ellipsis). Empty result →
  a fixed fallback line ("The provider returned an error.").
- The **raw** message is kept verbatim on the item for Details.

### Data — `TimelineReducer`

- New `Kind.ERROR`. Item gains `PromptError.Kind errorKind` and
  `String retryText` (both empty/null elsewhere).
- `appendPromptError(PromptError.Kind kind, String cleaned, String raw,
  String retryText)` appends one item: `body = cleaned`,
  `detail = raw`, `status = FAILED`, `id = "prompt-error-" + seq`
  (monotonic counter; unique even across resets), kind `ERROR`.
  It is never a TOOL, so shell folding (`isShellItem`) is untouched.
- `onPromptFinished(cancelled)` unchanged: a cancel adds no card
  (the stopped/Continue flow owns that case). Error items are local
  only — session-load replay never recreates them; `reset()` clears them.

### Wiring — `HomeActivity`

- `onPromptFinished`: append a card iff the reason is neither a cancel
  (`contains "cancel"`, as today) nor a known normal stop reason
  (`end_turn`, `max_tokens`, `max_turn_requests` — ACP `StopReason`
  plus the proven `end_turn`/`cancelled` fixture set). Any other
  reason — including future/unknown stop reasons — is treated as an
  error and classified (fail-loud beats fail-silent here; a spurious
  card on a new normal reason is a one-line allowlist addition). The
  card carries the last sent prompt text as `retryText` (tracked in
  `sendPromptText`), and renders below any partial streamed output
  (`finishStreamingChunks` already ran). Autoscroll follows existing
  `BottomStick` rules — stuck users see it land; unstuck users get the
  ↓ Latest pill. Nothing forces scroll.
- Session guard (builder-check resolution): cards append **only** when
  `sessionId` equals `mActiveSessionId` (strict). If a switch/reset
  happened while the prompt was in flight, the card is dropped with
  the rest of that finish handling — never planted under a new
  session, and Retry can never resend the old session's text.
  (Today's loose null-active pass is tightened for the error-card
  path only; the existing in-flight clearing is unchanged.)
- **No header repeat:** prompt-error statuses must not land in
  `mLastStatus` — filter in `onStatus` (keeps backend emission/tests
  intact). Filtered: (a) any status starting `prompt error:`; (b) the
  bare status exactly `acp not running` **only while a prompt is in
  flight** (`mInFlight`) — the identical string from session/new/load
  outside a prompt keeps today's header feedback. On a filtered
  prompt error, `onPromptFinished` also clears `mLastStatus` so the
  subline falls through to "Idle" per the mock, not whatever preceded
  the prompt. Builder call: a small named predicate next to the
  existing `session/delete failed` handling.
- The dead-handle `"acp not running"` prompt reason classifies as
  `GENERIC` (guidance: the backend isn't running; retry once it is)
  and gets a card like any other failed prompt.

### Rendering — new error holder in `HomeActivity`

`createHolder`/`bindHolder` gain a `Kind.ERROR` case with its own
programmatic views (existing pattern; no layout XML):

- Label row: `● <label>` in clay (`mClayColor`), 14sp.
- Body: guidance text in ink, then the cleaned provider line in muted
  text when it adds information (omitted for `GENERIC`, where it *is*
  the guidance). Derived at bind/render time, not stored separately on
  the item. Always selectable — copy works.
- Actions row (44dp pill buttons), by category:
  - `Retry` — always. Sends `retryText` through the existing
    `sendPromptText(text, false)` path (composer draft untouched; a new
    local echo appears below the card, and the card stays as the record
    of the failed attempt). Hidden when `retryText` is empty.
  - `Switch model` — `LIMIT` only, and only when the model option has
    values. Opens the existing picker: `showConfigPicker(ConfigChips.ID_MODEL)`.
  - `Open terminal` — `UNAUTHENTICATED` only. Explicit intent to
    `TermuxActivity` (same app, singleTask — brings the terminal
    forward); failure shows the existing toast.
  - All actions disabled while a prompt is in flight (and Switch while
    a config switch is pending); bind re-derives this on each render.
- `Details` toggle: collapsed by default; expanded shows `item.detail`
  verbatim in the existing monospace detail style, selectable. Own
  latch set keyed by item id, same semantics as `mExpandedWrites`
  (absent = collapsed). Shown only when `detail` differs from what is
  already visible (guidance + cleaned line) — otherwise there is
  nothing extra to reveal.

## Non-goals

- Non-prompt backend failures (`session/new|load|delete|set_config_option
  failed`) keep today's status-line behaviour.
- No auto-retry, no backoff timers, no retry scheduling hints.
- No structured `errorName`/code plumbing through `BackendListener` (v1
  text classification; revisit if a shape is missed).
- No persistence of error cards across process death or session reload.
- Mid-stream provider failures that arrive as normal chunks/results
  with an `end_turn`-style stop reason are out of scope unless the
  reason text itself classifies (proven shape is the JSON-RPC error
  callback — fixture above).

## Tests (CI-only, existing pure-helper patterns)

- `PromptErrorTest`: classification table including the exact captured
  unauthenticated string; 429/`RESOURCE_EXHAUSTED` JSON; `insufficient_quota`;
  limit-reached phrasing; precedence (unauth beats limit); null/empty →
  generic. Cleaning: wrapper prefixes stripped, nested inner `message`
  extracted from the fixture payload, whitespace collapsed, 240-cap,
  raw preserved.
- `TimelineReducerTest`: append adds one `ERROR` item after the user
  item with kind/cleaned/raw/retryText set and a unique id; second
  append gets a distinct id; `reset()` clears error items; cancelled
  `onPromptFinished` adds nothing.
- No device claim without a downloaded APK round (per project pattern).

## Files touched

- `app/.../home/PromptError.java` (new: classification + cleaning + copy)
- `app/.../home/TimelineReducer.java` (`Kind.ERROR`, item fields, append)
- `app/.../HomeActivity.java` (classify-on-finish, status filter,
  last-sent tracking, error holder + actions + Details latch)
- Tests: `PromptErrorTest.java` (new), `TimelineReducerTest.java` (appended cases)

## Commit + branch hygiene

Parent repo: this spec only. App repo: implement on a fresh branch from
current master (`feature/acp-backend` is stale vs cherry-picked master —
the #30/#35 pattern), commit per project convention, no local builds.
