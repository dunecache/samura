# Prompt Error Display Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Failed prompts render as quiet, persistent, actioned error cards in the timeline (classified 429/limit/unauthenticated/generic), instead of a raw single-line header status.

**Architecture:** Pure classification/cleaning in a new `PromptError` helper; `TimelineReducer` gains a `Kind.ERROR` item type appended on prompt failure; `HomeActivity` wires classification at prompt-finish, filters prompt-error statuses out of the header, and renders the card with Retry / Switch-model / Open-terminal actions plus a collapsed raw-details view.

**Tech Stack:** Plain framework Views (no Compose, no new dependencies), Quiet Terminal tokens (`mClayColor`, `mInkColor`, `mMuteColor`, `styleActionPill`), JUnit4 + Robolectric tests (existing `home`-package pattern), CI-only builds.

**Spec:** `docs/superpowers/specs/2026-12-16-prompt-error-display-design.md`

## Global Constraints

- Timeline is the ONLY place the error lives. Header subline = state only (Working / Idle / Stopped); after a filtered prompt error `mLastStatus` is cleared so it reads "Idle".
- Plain Views only, programmatic holder construction (existing `createHolder`/`bindHolder` pattern, no layout XML changes). ≥44dp action targets via existing `styleActionPill`. Reduced motion respected (no new animation).
- Classification precedence: unauthenticated → limit → rate-limited → generic. Normal stop reasons (`end_turn`, `max_tokens`, `max_turn_requests`) and cancels never produce a card; unknown reasons fail loud as `GENERIC`.
- Backend emission unchanged (`SamuraBackend` still emits `onStatus("prompt error: …")` + `onPromptFinished`); all filtering is HomeActivity-side.
- No local builds/tests (CI-only, per project pattern). Implement in `samura/app` on a fresh branch from current master (e.g. `feature/prompt-error-display`); `feature/acp-backend` is stale vs cherry-picked master. Tag commits with the spec (`#error-display` or the owning ticket if one is filed).
- No device/APK claim unless the user downloads an APK round.
- Error cards are local-only: never recreated by session-load replay, cleared by `reset()`.

## Review Focus

- A prompt error whose raw text contains a normal stop-reason word (e.g. a provider message mentioning "end_turn") pasted into `onPromptFinished` must NOT be swallowed by the allowlist — the reason string arriving there is an error message, and only the exact-token allowlist may skip it.
- `prompt error:` statuses filtered from the header must not take the correlated side-handling with them: the `session/delete failed` re-enable path in `onStatus` and the `ConfigChips` config-failure staleness check must keep working.
- A Retry tapped after a session switch must never resend the old session's text into the new session (strict session guard + active-session re-check at click time).
- `acp not running` from session/new or session/load while idle must still reach the header (filter applies only in-flight).
- Raw Details text and cleaned body must be selectable/copyable in the card (selection preserved), and the card must not break `BottomStick` autoscroll (no forced scroll when unstuck).

## File Structure

- Create: `app/app/src/main/java/com/termux/app/home/PromptError.java` — pure classify/label/guidance/clean + stop-reason allowlist predicate.
- Create: `app/app/src/test/java/com/termux/app/home/PromptErrorTest.java` — classification table + cleaning + allowlist tests.
- Modify: `app/app/src/main/java/com/termux/app/home/TimelineReducer.java` — `Kind.ERROR`, item fields (`errorKind`, `retryText`), `appendPromptError(...)`, reset/counter handling.
- Modify: `app/app/src/test/java/com/termux/app/home/TimelineReducerTest.java` — error-item append/reset/cancel cases.
- Modify: `app/app/src/main/java/com/termux/app/HomeActivity.java` — classification wiring in `onPromptFinished`, header filter in `onStatus`, last-sent tracking, error holder create/bind + actions + Details latch.

---

### Task 1: `PromptError` pure helper

**Files:**
- Create: `app/app/src/main/java/com/termux/app/home/PromptError.java`
- Test: `app/app/src/test/java/com/termux/app/home/PromptErrorTest.java`

**Interfaces:**
- Produces:
  - `PromptError.Kind` enum: `UNAUTHENTICATED, LIMIT, RATE_LIMITED, GENERIC`
  - `static PromptError.Kind classify(String rawMessage)` — case-insensitive signal match, precedence unauth → limit → rate; null/empty → `GENERIC`
  - `static String label(PromptError.Kind kind)` — "Not signed in" / "Limit reached" / "Rate limited" / "Something went wrong"
  - `static String guidance(PromptError.Kind kind)` — spec table text verbatim (GENERIC has none; see clean paragraph in spec — return "" and let the holder use cleaned)
  - `static String clean(String rawMessage)` — strip `prompt error:` / `Internal error:` / `Provider request failed with HTTP <code>:` wrappers, extract first nested JSON `message`, collapse whitespace, cap 240 chars with ellipsis, fallback "The provider returned an error."
  - `static boolean isNormalStopReason(String reason)` — true only for exact (trimmed, case-insensitive) `end_turn`, `max_tokens`, `max_turn_requests`; false for null/empty and for anything containing them as substrings
  - `static boolean isPromptErrorStatus(String status)` — true iff status starts with `prompt error:` (header filter predicate, HomeActivity-side)
- Consumes: nothing.

- [ ] **Step 1: Write the failing tests**

In `PromptErrorTest` (Robolectric runner, `@RunWith(RobolectricTestRunner.class)`, same pattern as `TokenCountsTest`):

```java
@Test public void unauthenticatedFromCapturedFixtureShape() {
    String raw = "Internal error: Provider request failed with HTTP 400: [{\n"
        + "  \"error\": {\n    \"code\": 400,\n"
        + "    \"message\": \"Missing or invalid Authorization header.\",\n"
        + "    \"status\": \"INVALID_ARGUMENT\"\n  }\n}]";
    assertEquals(PromptError.Kind.UNAUTHENTICATED, PromptError.classify(raw));
    assertEquals("Missing or invalid Authorization header.", PromptError.clean(raw));
}

@Test public void rateLimited429AndResourceExhausted() {
    assertEquals(PromptError.Kind.RATE_LIMITED,
        PromptError.classify("Provider request failed with HTTP 429: too many requests"));
    assertEquals(PromptError.Kind.RATE_LIMITED,
        PromptError.classify("{\"error\":{\"status\":\"RESOURCE_EXHAUSTED\"}}"));
}

@Test public void limitQuotaAndBilling() {
    assertEquals(PromptError.Kind.LIMIT,
        PromptError.classify("insufficient_quota: you exceeded your current quota"));
    assertEquals(PromptError.Kind.LIMIT, PromptError.classify("Usage limit reached"));
}

@Test public void unauthenticatedBeatsLimitOnPrecedence() {
    assertEquals(PromptError.Kind.UNAUTHENTICATED,
        PromptError.classify("401 unauthorized: billing quota also exceeded"));
}

@Test public void unknownAndNullAreGeneric() {
    assertEquals(PromptError.Kind.GENERIC, PromptError.classify(null));
    assertEquals(PromptError.Kind.GENERIC, PromptError.classify(""));
    assertEquals(PromptError.Kind.GENERIC, PromptError.classify("acp not running"));
    assertEquals(PromptError.Kind.GENERIC, PromptError.classify("socket exploded"));
}

@Test public void cleanStripsWrappersAndCapsLength() {
    assertEquals("boom", PromptError.clean("prompt error: Internal error: boom"));
    StringBuilder sb = new StringBuilder();
    for (int i = 0; i < 400; i++) sb.append('x');
    String longRaw = sb.toString();
    String cleaned = PromptError.clean(longRaw);
    assertTrue(cleaned.length() <= 241 && cleaned.endsWith("…"));
    assertEquals("The provider returned an error.", PromptError.clean("prompt error:  "));
    assertEquals("The provider returned an error.", PromptError.clean(null));
}

@Test public void labelsAndGuidanceAreTheSpecCopy() {
    assertEquals("Not signed in", PromptError.label(PromptError.Kind.UNAUTHENTICATED));
    assertEquals("Limit reached", PromptError.label(PromptError.Kind.LIMIT));
    assertEquals("Rate limited", PromptError.label(PromptError.Kind.RATE_LIMITED));
    assertEquals("Something went wrong", PromptError.label(PromptError.Kind.GENERIC));
    assertEquals("The provider rejected your sign-in. Run `opencode auth login` in the terminal, then retry.",
        PromptError.guidance(PromptError.Kind.UNAUTHENTICATED));
    assertEquals("This account hit its limit for this model. Switching models usually helps.",
        PromptError.guidance(PromptError.Kind.LIMIT));
    assertEquals("The provider is busy — your message didn't go through. Wait a moment, then retry.",
        PromptError.guidance(PromptError.Kind.RATE_LIMITED));
    assertEquals("", PromptError.guidance(PromptError.Kind.GENERIC));
    assertEquals("", PromptError.guidance(null));
    assertEquals("Something went wrong", PromptError.label(null));
}

@Test public void normalStopReasonsAreExactTokensOnly() {
    assertTrue(PromptError.isNormalStopReason("end_turn"));
    assertTrue(PromptError.isNormalStopReason(" max_tokens "));
    assertTrue(PromptError.isNormalStopReason("MAX_TURN_REQUESTS"));
    assertFalse(PromptError.isNormalStopReason("end_turn reached unexpectedly"));
    assertFalse(PromptError.isNormalStopReason("prompt error: end_turn"));
    assertFalse(PromptError.isNormalStopReason("cancelled"));
    assertFalse(PromptError.isNormalStopReason(null));
    assertFalse(PromptError.isNormalStopReason(""));
}

@Test public void promptErrorStatusPredicateMatchesPrefixOnly() {
    assertTrue(PromptError.isPromptErrorStatus("prompt error: boom"));
    assertFalse(PromptError.isPromptErrorStatus("session/list failed: acp not running"));
    assertFalse(PromptError.isPromptErrorStatus("acp not running"));
    assertFalse(PromptError.isPromptErrorStatus(null));
}
```

- [ ] **Step 2: Run test to verify it fails**

CI-only: push the test commit on the feature branch and run `gh run watch` on the resulting `Build APK + unit tests (samura)` run for `dunecache/samura-app`.
Expected: compile failure (`PromptError` does not exist) in `PromptErrorTest`.

- [ ] **Step 3: Implement `PromptError`**

Pure static helper, no Android dependencies. Signal substrings exactly per spec table:

- UNAUTHENTICATED: `401`, `unauthorized`, `unauthenticated`, `invalid api key`, `missing or invalid authorization`, `authentication`
- LIMIT: `insufficient_quota`, `limit reached`, `quota exceeded`, `exceeded your current quota`, `usage limit`, `billing`
- RATE_LIMITED: `429`, `rate limit`, `too many requests`, `resource_exhausted`

`clean(raw)`: null → fallback. Trim; strip leading `prompt error:`; strip leading `Internal error:`; strip `Provider request failed with HTTP <digits>:` (regex). Then: if the remainder contains `[` or `{`, try `new JSONObject(...)` / `new JSONArray(...)` parsing and walk for the first `message` string (depth-first, bounded); on parse failure fall back to regex `"message"\s*:\s*"([^"]*)"`. Collapse `\s+` to single spaces, trim, cap at 240 chars + `…`. Empty after all stripping → fallback "The provider returned an error.". Source level is Java 8 (`VERSION_1_8` in `app/build.gradle`), so no `String.repeat` in tests or code. Note: `clean` runs on the bare error message from the backend — HomeActivity strips the `prompt error: ` status prefix before calling classify/clean (the strip here is belt-and-braces for direct callers/tests).

- [ ] **Step 4: Run test to verify it passes**

Push and watch CI. Expected: all `PromptErrorTest` cases green (plus no regressions elsewhere).

- [ ] **Step 5: Commit**

```bash
git add app/src/main/java/com/termux/app/home/PromptError.java app/src/test/java/com/termux/app/home/PromptErrorTest.java
git commit -m "feat: classify and clean prompt provider errors (#error-display)"
```

---

### Task 2: `TimelineReducer` error items

**Files:**
- Modify: `app/app/src/main/java/com/termux/app/home/TimelineReducer.java`
- Test: `app/app/src/test/java/com/termux/app/home/TimelineReducerTest.java` (append cases; follow its existing builder helpers)

**Interfaces:**
- Consumes: `PromptError.Kind` (Task 1).
- Produces:
  - `TimelineReducer.Kind.ERROR` (add to enum; keep existing order, append at end)
  - `Item.errorKind` (`PromptError.Kind`, null elsewhere), `Item.retryText` (`String`, "" elsewhere)
  - `synchronized void appendPromptError(PromptError.Kind kind, String cleaned, String raw, String retryText)` — appends `{kind:ERROR, status:FAILED, body:cleaned(null→""), detail:raw(null→""), errorKind:kind, retryText:retryText(null→"")}`, id `"prompt-error-" + seq` with a monotonic counter that `reset()` does NOT clear; also `finishStreamingChunks(null)` first (same as `appendLocalUser`) so no cursor leaks onto the card.
  - `displayBody` unchanged (ERROR items have `promptInFlight` false at append; never streaming).

- [ ] **Step 1: Write the failing tests**

Append to `TimelineReducerTest` (adapt to its existing fixture-builder style):

```java
@Test public void promptErrorAppendsSingleFailedErrorItemAfterUserItem() {
    TimelineReducer r = new TimelineReducer(fakeClock());
    r.appendLocalUser("hello");
    r.appendPromptError(PromptError.Kind.RATE_LIMITED, "too busy", "raw-429", "hello");
    List<Item> items = r.getItems();
    assertEquals(2, items.size());
    Item err = items.get(1);
    assertEquals(Kind.ERROR, err.kind);
    assertEquals(Status.FAILED, err.status);
    assertEquals("too busy", err.body);
    assertEquals("raw-429", err.detail);
    assertEquals(PromptError.Kind.RATE_LIMITED, err.errorKind);
    assertEquals("hello", err.retryText);
    assertTrue(err.id.startsWith("prompt-error-"));
}

@Test public void promptErrorIdsStayUniqueAcrossAppendsAndReset() {
    TimelineReducer r = new TimelineReducer(fakeClock());
    r.appendPromptError(PromptError.Kind.GENERIC, "a", "a", "");
    String firstId = r.getItems().get(0).id;
    r.appendPromptError(PromptError.Kind.GENERIC, "b", "b", "");
    String secondId = r.getItems().get(1).id;
    assertNotEquals(firstId, secondId);
    r.reset();
    assertTrue(r.getItems().isEmpty());
    r.appendPromptError(PromptError.Kind.GENERIC, "c", "c", "");
    assertNotEquals(secondId, r.getItems().get(0).id);
}

@Test public void cancelledPromptFinishAddsNoErrorItem() {
    TimelineReducer r = new TimelineReducer(fakeClock());
    r.appendLocalUser("hi");
    r.onPromptFinished(true);
    assertEquals(1, r.getItems().size());
    assertEquals(Kind.USER, r.getItems().get(0).kind);
}

@Test public void promptErrorNullsAreSafe() {
    TimelineReducer r = new TimelineReducer(fakeClock());
    r.appendPromptError(null, null, null, null);
    Item err = r.getItems().get(0);
    assertEquals("", err.body);
    assertEquals("", err.detail);
    assertEquals("", err.retryText);
    assertEquals(Kind.ERROR, err.kind);
}
```

- [ ] **Step 2: Run test to verify it fails**

Push, watch CI. Expected: compile failure (`Kind.ERROR` / `appendPromptError` missing).

- [ ] **Step 3: Implement reducer changes**

Add `ERROR` to `Kind`; add `errorKind`/`retryText` fields with `""`/null defaults in the `Item` constructor; add `appendPromptError` per Interfaces; counter field survives `reset()`.

Check `displayBody`/`finishStreamingChunks` interaction: `finishStreamingChunks(null)` before appending mirrors `appendLocalUser`; ensure the new item is not marked streaming and earlier streaming chunks freeze (existing test `cancelledPromptFinishAddsNoErrorItem` plus existing streaming tests must stay green).

- [ ] **Step 4: Run test to verify it passes**

Push, watch CI. Expected: new cases + full `TimelineReducerTest` green.

- [ ] **Step 5: Commit**

```bash
git add app/src/main/java/com/termux/app/home/TimelineReducer.java app/src/test/java/com/termux/app/home/TimelineReducerTest.java
git commit -m "feat: timeline error items for failed prompts (#error-display)"
```

---

### Task 3: HomeActivity wiring + error card rendering

**Files:**
- Modify: `app/app/src/main/java/com/termux/app/HomeActivity.java`

**Interfaces:**
- Consumes: `PromptError` (Task 1), `TimelineReducer.Kind.ERROR` + `appendPromptError` (Task 2), existing `showConfigPicker(ConfigChips.ID_MODEL)`, `sendPromptText(String, boolean)`, `styleActionPill(TextView)`, `showToast(String)`, `mClayColor`/`mInkColor`/`mMuteColor`, `R.drawable.home_detail_background`.
- Produces: visible behavior only (no new public API).

- [ ] **Step 1: Header filter in `onStatus`**

In the `onStatus` runnable (currently ~line 467): if `PromptError.isPromptErrorStatus(status)`, skip the `mLastStatus` assignment (and skip the `updateStatusSubline()` call it feeds — call it only when something changed; keep the `session/delete failed` handling untouched and before/after this check so it still runs). Also skip when `status` is exactly `"acp not running"` **and** `mInFlight` is true. Everything else unchanged, including the `ConfigChips.failedSessionId` staleness guard.

- [ ] **Step 2: Last-sent tracking + classify-on-finish**

Add `private String mLastSentText = "";` — set in `sendPromptText(String text, boolean clearInput)` (`mLastSentText = text;`). In `onPromptFinished` (~line 633), inside the existing active-session guard block, after the existing cancelled/in-flight handling:

```java
boolean errorFinish = reason != null && !cancelled
    && !PromptError.isNormalStopReason(reason)
    && sessionId != null && sessionId.equals(mActiveSessionId);
if (errorFinish) {
    String raw = reason.startsWith("prompt error: ")
        ? reason.substring("prompt error: ".length()) : reason;
    PromptError.Kind kind = PromptError.classify(raw);
    mReducer.appendPromptError(kind, PromptError.clean(raw), raw, mLastSentText);
    mLastStatus = "";
}
```

Note the backend delivers the bare message as the finish reason on the error path (`SamuraBackend.java:712`) and `"acp not running"` on the dead-handle path — both classify fine. `renderTimeline()` already runs in this block; keep ordering: `mReducer.onPromptFinished(cancelled)` first (freezes stream), then append, then render. Strict equality on session (not the loose null-pass) gates the append only.

- [ ] **Step 3: Error holder create/bind**

- `createHolder`: add `case ERROR: return createErrorHolder();`
- `bindHolder`: add `case ERROR: bindErrorHolder(holder, item); break;`
- New holder fields on `ItemViewHolder`: `TextView errorLabelView; TextView errorGuidanceView; TextView errorCleanedView; TextView errorDetailView; View errorActionsRow; TextView errorRetryButton; TextView errorSwitchButton; TextView errorTerminalButton; TextView errorDetailsToggle;` (reuse `labelView`/`bodyView` only if cleaner — but dedicated fields keep the pooled-holder reset auditable; reset all in bind).
- `createErrorHolder()`: vertical column — label (`makeText("", 14f, mClayColor)`, "● " prefix applied at bind), guidance (`makeText("", 14f, mInkColor)`, selectable), cleaned line (`makeText("", 14f, mMuteColor)`, selectable, GONE until bind decides), actions row (horizontal, three pills created but GONE until bind), Details toggle (`makeText("Details ›", 14f, mMuteColor)`, 44dp min height, GONE until bind), detail view (monospace 12sp ink on `home_detail_background`, padding like `bindToolHolder` detail, selectable, GONE). Pills via `makeText(label, 14f, mInkColor)` + `styleActionPill(pill)` + contentDescription = label.
- `bindErrorHolder(holder, item)`:
  - label: `"● " + PromptError.label(item.errorKind)`
  - guidance text: `PromptError.guidance(item.errorKind)`; for `GENERIC`, guidance view text = `item.body` (the cleaned message) and cleaned view GONE. For categorized kinds: guidance shown as-is; cleaned line (`item.body`) shown muted **only when** `item.body` is non-empty, differs from guidance, and is not contained in guidance; else GONE.
  - actions visibility: Retry iff `item.retryText` non-empty; Switch model iff `errorKind == LIMIT` and model option has values (`ConfigChips.findById(mActiveConfigOptions, ConfigChips.ID_MODEL)` non-null with non-empty options — same condition as `applyChipState` for the model chip); Open terminal iff `errorKind == UNAUTHENTICATED`. Actions row GONE when no pill visible.
  - action enabled state: all pills disabled (`setEnabled(false)`, alpha 0.4f) while `mInFlight`; Switch additionally disabled while `mPendingConfig != null`; Retry additionally requires `mActiveSessionId != null && mService != null`. Buttons are recycled-holder-safe: set enabled/alpha every bind.
  - Details: visible iff `item.detail` non-empty AND differs from the concatenation of visible guidance+cleaned text; detail view text = `item.detail` verbatim (selectable), visibility from a new `Set<String> mExpandedErrorDetails` latch keyed by `item.id` (absent = collapsed). Toggle text flips `Details ›` / `Details ⌄`.
- Click handlers (set once in create, reading `holder.item` at click time):
  - Retry: if `mService == null || mActiveSessionId == null || mInFlight` return; re-check `holder.item != null && holder.item.retryText` non-empty; `sendPromptText(holder.item.retryText, false)`.
  - Switch model: `showConfigPicker(ConfigChips.ID_MODEL)` (existing guards inside apply).
  - Open terminal: `Intent intent = new Intent(this, TermuxActivity.class); intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP); try { startActivity(intent); } catch (Exception e) { showToast("Could not open terminal"); }`
  - Details toggle: flip `item.id` in `mExpandedErrorDetails`, then rebind just this holder (call `bindErrorHolder`) or `renderTimeline()` — prefer the local rebind.
- Field: `private final Set<String> mExpandedErrorDetails = new HashSet<>();` next to `mExpandedTasks`.
- **Holder recycling audit:** `bindErrorHolder` must reset every error holder view's visibility/text/enabled from the item (no stale pill from a previous item). Since error holders are created per-slot-key and slot keys are `kind:"id"`, a holder never migrates between items — but still set everything explicitly.
- Tool-holder ticker paths (`needsTickerIn`) ignore ERROR items (kind check already TOOL/THOUGHT only) — verify no change needed.

- [ ] **Step 4: Verify compile + tests on CI**

Push and watch CI (`Build APK + unit tests (samura)`). Expected: green — full unit suite (no new test in this task; behavior pinned by Tasks 1–2). If the Maven-429 Robolectric infra flake hits, re-run failed jobs once (`gh run rerun --failed`) before treating as real.

- [ ] **Step 5: Commit**

```bash
git add app/src/main/java/com/termux/app/HomeActivity.java
git commit -m "feat: failed-prompt error cards with actions (#error-display)"
```

---

## Self-Review Notes

- Spec coverage: classification table + cleaning (Task 1); `Kind.ERROR` + append + reset semantics (Task 2); header filter both arms + `mLastStatus` clear (Task 3 Step 1–2); strict session guard (Task 3 Step 2); Retry/Switch/Open-terminal/Details + 44dp pills + selectable text (Task 3 Step 3); non-goals held (no backend changes, no auto-retry, no persistence, load/new/delete/config statuses untouched).
- Review Focus items pinned: exact-token allowlist test (Task 1), in-flight-only `acp not running` filter + delete/config paths untouched (Task 3 Step 1, code-inspected), strict-session append + retry re-check (Task 3 Steps 2–3), selectable detail/body (Task 3 Step 3), BottomStick untouched (no scroll code changed).
- Type consistency: `PromptError.Kind`, `classify/label/guidance/clean/isNormalStopReason/isPromptErrorStatus`, `appendPromptError(Kind, String, String, String)`, `Item.errorKind/retryText` used identically across tasks.
