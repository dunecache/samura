# Setup Sequence UI Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** First launch shows one calm setup sequence (bootstrap → OpenCode download → ready) driven by backend-owned provisioning state, instead of the stock spinner + invisible download.

**Architecture:** A pure-Java `ProvisioningState` holder in the service layer is the single source of truth (phase, byte progress, paused, failed). `BinaryProvisioner` progress and `SamuraBackend` outcome counters publish into it; `TermuxInstaller` gains a progress callback replacing its `ProgressDialog` on the setup path. A new launcher `SetupActivity` renders the state and forwards to the host activity only on READY; later updates publish into the same state for quiet in-chat rendering (#14).

**Tech Stack:** Java 8 Android (framework Views, no Compose), JUnit 4 / Robolectric unit tests, Gradle CI on GitHub Actions.

**Spec:** `docs/superpowers/specs/2026-12-14-setup-sequence-ui-design.md`

## Global Constraints

- Quiet Terminal tokens (exact): bg `#1d1c18`, raised `#27261f`, line `#35332b`, ink `#e2dfd2`, mute `#9b978a`, leaf `#a3b588`, clay `#d0a868`, bad `#d58a7c`.
- Plain framework Views only — no Compose, no new dependencies, no custom fonts (system sans UI text, system monospace byte counts).
- Touch targets ≥ 44dp; safe-area insets respected; reduced-motion respected (no pulse/indeterminate animation when reduced).
- applicationId `dev.samura`, targetSdk 28, arm64 only — unchanged by this plan.
- Builds/tests in CI only (owner rule): push branch, watch GitHub Actions. No local Gradle/emulator builds as evidence.
- Existing `BackendListener` prompt/permission contract unchanged; provisioning state is additive.
- Sequence gates only when nothing usable is installed; later updates never block chat (previous version keeps running).

## Review Focus

- **Process death mid-download** — provisioner `.part` must survive; relaunch shows cumulative % > 0 and resumes via Range, never restarts at 0% (Task 2 tests, Task 6 manual).
- **Stamp-valid but initialize-failing binary** — must never forward to host; bounded retries land in FAILED with working Try again (Task 2 tests, Task 6 manual).
- **Rotation/activity recreation during download** — snapshot-on-subscribe replays state; no phase restart, no duplicate installer/backend start (Task 1 tests, Task 6 manual).
- **Offline first install** — paused clay state, auto-resume on reconnect, no FAILED loop while merely offline (Task 2 tests, Task 6 manual).
- **Bootstrap extraction failure** — FAILED + Try again inside the sequence, exactly one retry surface (no leftover AlertDialog on the setup path), pre-flight fatal dialogs unchanged (Task 3, Task 6 manual).

---

## File Structure

This repo (`samura/`, plan/spec only) — no product code here.

`samura-app` (`app/` clone, branch `feature/acp-backend`):

- Create: `app/src/main/java/com/termux/app/backend/ProvisioningState.java` — pure-Java state holder (snapshot, subscribe, throttled publishers).
- Modify: `app/src/main/java/com/termux/app/backend/BinaryProvisioner.java` — `Result.FailureKind`, optional progress sink.
- Modify: `app/src/main/java/com/termux/app/backend/SamuraBackend.java` — publish state, failure counters/bounds, `retryProvisioning()`.
- Modify: `app/src/main/java/com/termux/app/TermuxService.java` — owns the state instance; binder getters; wiring.
- Modify: `app/src/main/java/com/termux/app/TermuxInstaller.java` — progress callback overload; dialog only on legacy path.
- Create: `app/src/main/java/com/termux/app/SetupActivity.java` — sequence screen + routing.
- Create: `app/src/main/res/layout/activity_setup.xml`, colors/strings additions.
- Modify: `app/src/main/AndroidManifest.xml` — SetupActivity becomes MAIN/LAUNCHER.
- Test: `app/src/test/java/com/termux/app/backend/ProvisioningStateTest.java` (new), additions to `BinaryProvisionerTest.java`, `SamuraBackendTest.java`.

---

### Task 1: ProvisioningState holder

**Files:**
- Create: `app/src/main/java/com/termux/app/backend/ProvisioningState.java`
- Test: `app/src/test/java/com/termux/app/backend/ProvisioningStateTest.java`

**Interfaces:**
- Produces:
  - `public final class ProvisioningState` with nested `public enum Phase { BOOTSTRAP, OPENCODE_DOWNLOAD, PREPARING, READY, FAILED }`
  - `public static final class Snapshot { public final Phase phase; public final long bytesDownloaded; public final long totalBytes; public final boolean paused; public final String detail; public final boolean retryable; }` (`bytesDownloaded`/`totalBytes` = -1 unless downloading; `detail` may be null)
  - `public interface Listener { void onProvisioningState(Snapshot s); }`
  - `public ProvisioningState()` and `ProvisioningState(java.util.function.LongSupplier clockMillis)` (test seam)
  - `public synchronized Snapshot snapshot()`
  - `public Snapshot subscribe(Listener l)` — registers and immediately delivers current snapshot, returns it
  - `public void unsubscribe(Listener l)`
  - `public void beginBootstrap()`, `public void bootstrapProgress(int entriesExtracted)` (detail = entries count string is caller's job; here just sets detail via `setDetail` below if needed — keep simple: `bootstrapProgress` stores count in detail as decimal string)
  - `public void beginDownload()`, `public void downloadProgress(long downloaded, long total)` — sets phase `OPENCODE_DOWNLOAD`, clears paused; byte-only updates throttled to 100 ms by injected clock (phase changes and paused changes always emit)
  - `public void setPaused(boolean paused, String detail)`
  - `public void preparing(String detail)`
  - `public void ready()`
  - `public void failed(String detail, boolean retryable)`
  - `public static boolean shouldEnterSetup(Snapshot s)` — `s == null || s.phase != Phase.READY`
- Listener exceptions must never break publishers (catch `RuntimeException` per listener, existing callback-isolation style).

- [ ] **Step 1: Write the failing tests**

In `ProvisioningStateTest` (plain JUnit, fake clock `AtomicLong`):
- `initialSnapshotIsBootstrap` — phase BOOTSTRAP, bytes -1.
- `subscribeDeliversSnapshotImmediately` — recording listener gets current snapshot synchronously on subscribe.
- `downloadProgressThrottlesByteOnlyUpdates` — fake clock: two progress calls 10 ms apart notify once; after +100 ms notify again; phase-change call always notifies.
- `pausedFlagSurvivesProgressResets` — setPaused(true) then downloadProgress clears paused.
- `failedCarriesDetailAndRetryable` — fields round-trip.
- `shouldEnterSetupFalseOnlyWhenReady` — truth table incl. null.
- `throwingListenerDoesNotBreakPublisher` — second listener still notified.

- [ ] **Step 2: Run test to verify it fails** — via CI push of the test-only commit on the branch is wasteful; instead verify by inspection that class does not exist yet (compile would fail). Record "fails: cannot find symbol ProvisioningState" expectation; real run is Step 4 CI.

- [ ] **Step 3: Implement `ProvisioningState`** exactly per Interfaces. Synchronized methods; listeners notified outside the lock snapshot copy to avoid deadlocks; throttle: keep `lastProgressEmitMs`, `lastEmittedBytes/Total`.

- [ ] **Step 4: Push + watch CI** — commit tests+impl, push `feature/acp-backend`, watch the samura build run; expect `ProvisioningStateTest` green, everything else still green.

- [ ] **Step 5: Commit** `feat: ProvisioningState holder for setup sequence (#14 state)`

### Task 2: Publish into state from provisioner + backend (bounded failures)

**Files:**
- Modify: `app/src/main/java/com/termux/app/backend/BinaryProvisioner.java`
- Modify: `app/src/main/java/com/termux/app/backend/SamuraBackend.java`
- Modify: `app/src/main/java/com/termux/app/TermuxService.java`
- Test: `app/src/test/java/com/termux/app/backend/BinaryProvisionerTest.java`, `SamuraBackendTest.java`

**Interfaces:**
- Consumes: `ProvisioningState` (Task 1), `BinaryProvisioner.Result` + new `FailureKind`.
- Produces:
  - `BinaryProvisioner.Result.FailureKind { NONE, DOWNLOAD, CHECKSUM, EXTRACT, TERMINAL }` + `public final FailureKind failureKind` on `Result` (TERMINAL = SDK too old, insufficient space, invalid pin)
  - `BinaryProvisioner.ProgressSink { void onProgress(long downloaded, long total); }` + `public void setProgressSink(ProgressSink sink)` (null disables; production `HttpURLConnection` path already reports cumulative bytes — wire it: the existing internal 10%-status listener additionally forwards to the sink)
  - `SamuraBackend` gains `ProvisioningState` via new constructor param + `create(...)` param; `public void retryProvisioning()` (resets counters/halt, clears backoff, calls `spawnAndInitialize()` when running)
  - `TermuxService.getProvisioningState()`, `TermuxService.retryProvisioning()` delegating to backend (null-safe like sibling `samura*` methods)

Behavior (spec §4):
- `ensureInstalled` start → `beginDownload()`; progress sink → `downloadProgress` (state itself throttles); verified-but-not-spawned → `preparing(...)`; initialize success → `ready()` + counter resets (extends existing success callback beside `acp ready` status).
- Outcome `FAILED`:
  - `CHECKSUM`: increment consecutive counter; `< 3` → paused=false, `setPaused(true, "Download verification failed — retrying")` + existing 60 s provision-retry schedule; `>= 3` → `failed("Download keeps failing verification", true)`, halt auto-retries (`provisioningHalted = true`, watcher skips `spawnAndInitialize` while halted).
  - `TERMINAL`: `failed(result.message, true)` + halted (Try again re-runs the check).
  - `DOWNLOAD`/`EXTRACT`: `setPaused(true, "Waiting for connection…")` for DOWNLOAD, detail from message for EXTRACT + existing provision-retry schedule; no halt.
  - Any `READY*` outcome resets checksum counter.
- Spawn exception or initialize error: increment init-failure counter (reset on initialize success); `>= 5` → `failed("OpenCode keeps failing to start", true)` + halted; below bound: existing backoff/retry unchanged. `retryProvisioning()` clears counters + halted + `nextRetryAtMs=0` + respawn.
- Watcher loop: `if (provisioningHalted) continue;` before respawn (still polls stop-healing other paths unaffected).

- [ ] **Step 1: Write failing tests** — `BinaryProvisionerTest`: result kinds for checksum mismatch (`CHECKSUM`), download IOException (`DOWNLOAD`), SDK gate (`TERMINAL`); progress sink receives cumulative bytes. `SamuraBackendTest`: fake provisioner returning CHECKSUM FAILED ×3 → state FAILED retryable + no 4th spawn attempt until `retryProvisioning()`; init-error factory ×5 → FAILED + halt; success resets counters; DOWNLOAD failure → paused state then success → READY.
- [ ] **Step 2: Observe failure reason** — compile errors expected (new symbols); record.
- [ ] **Step 3: Implement** per Interfaces/behavior above. Update all `new BinaryProvisioner.Result(...)` sites with a kind; update `SamuraBackend` test constructor calls for the new state param (pass `new ProvisioningState()`); `TermuxService.startSamuraBackend` builds state field once and passes it + `provisioner.setProgressSink((d, t) -> state.downloadProgress(d, t))` before `create(...)`.
- [ ] **Step 4: Push + watch CI** — expect all backend tests incl. new ones green.
- [ ] **Step 5: Commit** `feat: publish provisioning state from backend with bounded failures`

### Task 3: TermuxInstaller progress callback (dialog only on legacy path)

**Files:**
- Modify: `app/app/src/main/java/com/termux/app/TermuxInstaller.java`
- Test: compile-cover via existing flows; add Robolectric test only if trivial (installer is static/Android-heavy — do not force it; coverage is Task 6 manual + existing installer behavior checks)

**Interfaces:**
- Consumes: nothing new.
- Produces:
  - `public interface BootstrapProgressListener { void onBootstrapProgress(int entriesExtracted); void onBootstrapFailed(String detail); void onBootstrapComplete(); }` nested in `TermuxInstaller`
  - `public static void setupBootstrapIfNeeded(Activity activity, BootstrapProgressListener listener, Runnable whenDone)` — listener may be null (legacy dialog behavior, used by current `TermuxActivity` until Task 4 reroutes it)
  - 2-arg overload delegates with null listener.

Behavior:
- Prefix-already-present early return (`TermuxInstaller.java:106-112`): if listener != null, call `onBootstrapComplete()` before `whenDone`.
- Extraction thread: if listener != null, skip `ProgressDialog` creation/dismiss; increment a counter per zip entry processed (SYMLINKS.txt counts as an entry) and call `onBootstrapProgress(count)` (throttling is the state's job, Task 1).
- Extraction-thread error sites (staging delete, prefix delete, staging/prefix accessibility, symlink ensure, entry ensure, catch-all): when listener != null, still send crash-report notification, then call `listener.onBootstrapFailed(detail)` and return **without** `showBootstrapErrorDialog`; `whenDone` NOT called.
- Success: `listener.onBootstrapComplete()` then existing `runOnUiThread(whenDone)`.
- Pre-flight errors before the thread starts (primary-user, files-dir checks, lines 65–115): unchanged dialogs/exit + notifications regardless of listener.
- Try-again recursion inside `showBootstrapErrorDialog` stays legacy-only.

- [ ] **Step 1: Verify current call sites** — `grep -rn setupBootstrapIfNeeded app/app/src/main/java`: expect `TermuxActivity.java:399` only; confirm no test calls it.
- [ ] **Step 2: Implement** per Interfaces/behavior. Keep diff mechanical: wrap each dialog call site with `if (listener != null) { fail(listener, detail); return; }` pattern via one private helper `failExtraction(listener, activity, detail)`.
- [ ] **Step 3: Push + watch CI** — expect green (legacy path unchanged for TermuxActivity).
- [ ] **Step 4: Commit** `refactor: installer progress callback, dialog only on legacy path`

### Task 4: SetupActivity, routing, layout

**Files:**
- Create: `app/app/src/main/java/com/termux/app/SetupActivity.java`
- Create: `app/app/src/main/res/layout/activity_setup.xml`
- Modify: `app/app/src/main/res/values/strings.xml` (setup_* strings), `app/app/src/main/res/values/colors.xml` if present (else create `colors_samura.xml`? — builder follows existing resource patterns; tokens below must become resources, not hex literals in Java)
- Modify: `app/app/src/main/AndroidManifest.xml` (move MAIN/LAUNCHER to SetupActivity; keep TermuxActivity exported + its LEANBACK/IOT filters)
- Test: routing predicate already covered Task 1 (`shouldEnterSetup`); activity rendering verified manually in Task 6.

**Interfaces:**
- Consumes: Tasks 1–3 (`ProvisioningState`, `TermuxService.getProvisioningState()/retryProvisioning()`, `TermuxInstaller` overload), `BinaryProvisioner.installedBinaryIfCurrent()` is NOT used for routing (state-only, per spec §2 resolution).
- Token resources (exact): `samura_bg #1d1c18`, `samura_raised #27261f`, `samura_line #35332b`, `samura_ink #e2dfd2`, `samura_mute #9b978a`, `samura_leaf #a3b588`, `samura_clay #d0a868`, `samura_bad #d58a7c`.

Behavior:
- `onCreate`: if state (from service binder after bind) is READY → forward immediately. Service access pattern mirrors `TermuxActivity` (bind in onCreate; service `onCreate` already starts backend thread) **except ordering**: if prefix missing, run installer first and only `startService`/bind after `onBootstrapComplete` gives phase edge — implement as: call installer overload with a listener that publishes into the service's state via a static? No — installer listener lives in the Activity; Activity owns translating installer callbacks into state calls is wrong layering (state is service-owned). Resolve concretely: `SetupActivity` holds the installer listener and forwards progress into state through the bound service; if service not yet bound, buffer latest bootstrap progress locally and flush on bind. On installer complete → start/bind service → backend provisioning publishes download/preparing/ready. If service already bound/running (warm), subscribe immediately and skip installer when prefix present (installer early-return path handles complete).
- Forwarding: one host-opening helper (single `Intent` construction site, e.g. `openHost()` starting `TermuxActivity`) + `finish()`. Flags: builder settles (suggest `FLAG_ACTIVITY_NEW_TASK | FLAG_ACTIVITY_CLEAR_TASK` omitted — plain start + finish is enough given singleTask host).
- Rendering from `Snapshot` on main thread: title by phase ("Setting up" / "Preparing OpenCode" / "Couldn't finish setup" on FAILED); step rows Bootstrap/OpenCode/Ready with done(✓ leaf)/active(● leaf)/upcoming(○ mute) marks — text glyphs, not images; horizontal `ProgressBar`: determinate (max=total) in `OPENCODE_DOWNLOAD` when total>0 else indeterminate; indeterminate in `BOOTSTRAP`; clay tint while `paused`, bad tint on FAILED; byte text monospace `73 / 117 MB` (format helper, MB with 0 decimals, hidden when total unknown); detail line muted; FAILED → "Try again" (calls `TermuxService.retryProvisioning()`; for BOOTSTRAP-phase FAILED, re-invoke installer instead — track which phase failed from snapshot.detail/phase) + "Exit" (finishAffinity).
- Reduced motion: `Settings.Global.ANIMATOR_DURATION_SCALE == 0` → indeterminate progress bars become static (no animation) — builder implements via `ProgressBar.isIndeterminate` still renders animated; acceptable fallback: keep determinate-only rendering (bootstrap shows step text without bar animation by hiding bar when reduced). Builder's call within this constraint.
- TalkBack: `accessibilityLiveRegion="polite"` on title+detail container; byte text not live (avoid chatter).
- Rotation: `configChanges` includes orientation|screenSize|smallestScreenSize|density|screenLayout|keyboard|keyboardHidden|navigation (match TermuxActivity) + state resubscribe in onResume/onPause pairing.

- [ ] **Step 1: Resources** — colors + setup strings (Preparing, Waiting for connection, Resumes automatically…, Download verification failed…, Try again, Exit, step names) in `strings.xml`.
- [ ] **Step 2: Layout** — `activity_setup.xml`: root bg samura_bg, wordmark TextView (Samura, mute, small), title, three step rows (mark + label), progress bar, byte-count monospace, detail line, horizontal button row (Try again/Exit, gone unless FAILED), ≥44dp buttons, padding = safe-area via `fitsSystemWindows`.
- [ ] **Step 3: SetupActivity** per Behavior; manifest launcher move.
- [ ] **Step 4: Push + watch CI** — expect green incl. lint for resources/manifest.
- [ ] **Step 5: Commit** `feat: SetupActivity first-run sequence with quiet provisioning UI`

### Task 5: Service binder + legacy host compatibility

**Files:**
- Modify: `app/app/src/main/java/com/termux/app/TermuxService.java` (if not fully done in Task 2)
- Modify: `app/app/src/main/java/com/termux/app/TermuxActivity.java` only if compile requires (it should keep working unchanged: it still calls 2-arg installer + binds service)

**Interfaces:**
- Consumes: Task 4 (service started/bound from SetupActivity after extraction).
- Produces: none new beyond Task 2's `getProvisioningState()/retryProvisioning()`.

- [ ] **Step 1: Audit TermuxActivity flows** — failsafe/session intents still reach terminal host; TermuxService `onCreate` backend start must not race installer when launched via SetupActivity ordering (Task 4 binds after extraction; direct TermuxActivity launches (shortcuts) keep today's behavior).
- [ ] **Step 2: Fix any compile/behavior break** surfaced by Task 4 CI.
- [ ] **Step 3: Push + watch CI.**
- [ ] **Step 4: Commit** `fix: keep legacy host working behind setup routing` (skip commit if no changes needed — note in PR).

### Task 6: On-device verification + report

**Files:**
- Create: `docs/verification-2026-12-14-setup-sequence.md` (this repo)

**Interfaces:** none. Manual runbook on the reference device with the CI APK (dev.samura installs alongside stock Termux).

- [ ] **Step 1: Fresh install** — install CI arm64 APK; launch: setup sequence (not terminal), bootstrap step completes, download shows cumulative %, ready hands off to terminal host. Record logcat `[samura]` lines.
- [ ] **Step 2: Warm relaunch** — no sequence flash beyond brief Preparing; no binary re-download (stamp hit in logs).
- [ ] **Step 3: Kill mid-download** — `am force-stop dev.samura` at ~50%, relaunch: resumes above 0%.
- [ ] **Step 4: Offline** — airplane mode mid-download: clay waiting state; reconnect: auto-resumes without tap.
- [ ] **Step 5: Rotation** — rotate during download and extraction: sequence intact, phase not restarted.
- [ ] **Step 6: Bounded failure spot-check** — only if a safe injection exists (e.g. temporarily corrupt staging sidecar via run-as on debuggable build): FAILED + Try again works, host never entered early. If injection is unsafe/unavailable, record as unit-test-covered only.
- [ ] **Step 7: Fix loop** — defects go back to owning task's commit style; re-run affected items.
- [ ] **Step 8: Write report + final CI gate** — all PR #4 checks green; commit `docs: setup sequence verification report`.

## Self-Review

- Spec coverage: §1 state → Tasks 1–2; §2 routing/activity → Task 4 (+predicate Task 1); §3 seams → Tasks 2–3; §4 failures → Tasks 2–3 + Task 6; verification criteria 1–7 → Tasks 1,2,6. ✓
- Type consistency: `ProvisioningState.Snapshot/Phase/Listener`, `shouldEnterSetup`, `FailureKind`, `retryProvisioning()`, `BootstrapProgressListener` used identically across tasks. ✓
- Review Focus items each owned: resume (T2/T6), initialize-bound (T2/T6), rotation (T1/T6), offline pause (T2/T6), extraction FAILED single-surface (T3/T6). ✓
- No task depends on local builds; every test step routes through CI push per owner rule. ✓
