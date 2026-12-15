# Setup sequence — on-device verification (2026-12-14)

Device: reference Android device (arm64), stock Termux (`com.termux`)
coexisting with `dev.samura`. APKs installed by tapping CI artifacts
downloaded to `~/storage/downloads/` (shell-side `pm install` cannot
read app-private paths / lacks permission).

## Proven on device

- **Fresh install sequence (pre-fix build):** launcher opens
  SetupActivity (not terminal); Bootstrap step completes; OpenCode
  step shows determinate progress (`3 / 111 MB`, screenshot
  `Screenshot_20261214_224239.jpg`). Content was flush to screen
  edges — fixed by layout redesign `c4c837a` (inner-container
  padding, centered group, reordered detail/bytes).
- **Spawn failure found + fixed:** after download, FAILED
  "OpenCode keeps failing to start" (5 bounded retries). Diagnosis
  (subagent code review): fresh installs have no `files/home`;
  second-stage and acp spawns use it as cwd and `ProcessBuilder`
  throws `error=2` every attempt. Fix `e64fe5e`: `SamuraBackend.start()`
  mkdirs HOME + HOME/tmp before spawning; regression test
  `startCreatesMissingHomeAndTmp` green in CI.
- **READY after fix:** updated APK installed over existing data,
  app launches past setup and **lands on the terminal** — SetupActivity
  forwards only on READY (successful ACP `initialize`), so ACP is
  running. Stock Termux session (this verification) coexists
  throughout: no interference.
- **Kill-mid-download resume verified (user-confirmed 2026-12-15):**
  app killed during the OpenCode download, relaunched, and the
  download resumed/completed successfully (resumable `.part` +
  Range path exercised on device).
- **Not visible cross-uid (recorded):** from stock Termux, Samura's
  processes/logcat/dumpsys are inaccessible (uid isolation, DUMP
  permission) — verified empirically. In-app state is the only
  user-visible signal until #14.

## Covered by unit tests (CI), not re-proven manually

- Resumable download: partial kept on failure, Range resume,
  ETag/200-restart/416 handling (`BinaryProvisionerTest`,
  8 resume tests from #11).
- Bounded failures: checksum ×3 → FAILED, init ×5 → FAILED,
  counters reset on success, paused-not-FAILED for DOWNLOAD
  (`SamuraBackendTest`, Task 2 + fix round).
- Snapshot-on-subscribe / throttle / listener isolation
  (`ProvisioningStateTest`).
- Bounded-failure spot-check injection on device: skipped as
  unsafe/unavailable on this setup (no run-as); covered above.

## Deferred (with reason)

- Kill-mid-download and offline-toggle resume on device: binary
  already installed post-fix; re-testing needs another clear-data
  cycle. The dedicated self-update verification ticket (#16)
  covers kill/resume on device properly once #13 lands.
- Rotation during phases: activity declares the same
  `configChanges` as the host and state is service-owned
  (snapshot replay) — by construction + unit tests; manual
  rotation check deferred to #16.
- Prompt streaming / permission approve+deny / shell tool:
  blocked on UI — no driver/chat surface exists yet (first-screen
  project, #14). ACP initialize→session path is proven by the
  READY landing above and by the bionic spike fixtures.
- Orphan check after service stop: not observable cross-uid from
  here; stop-path code destroys the tracked handle (Task 2 tests
  cover destroy ordering).
