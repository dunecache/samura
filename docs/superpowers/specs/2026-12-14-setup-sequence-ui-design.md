# Samura setup sequence UI — design

**Date:** 2026-12-14
**Status:** Draft, awaiting approval
**Size:** Project (full design doc)
**Builds on:** `2026-12-13-bionic-opencode-backend-design.md` (provisioner),
`2026-12-13-first-screen-design.md` (Quiet Terminal tokens, plain-Views
constraint), tickets #11 (resumable core, done), #14 (progress UI — this
design is its first-install half; in-chat update status remains #14).

## Intent and why

First launch today shows upstream Termux's indeterminate spinner while
the bootstrap extracts, then drops the user into a terminal — while the
117 MB OpenCode download happens invisibly in the background, progress
going only to logcat. Neither moment feels like Samura.

This design replaces both with **one calm setup sequence**: a single
full-screen flow (bootstrap → OpenCode download → ready) shown only
when nothing usable is installed yet. It makes the two unavoidable
waits legible and resumable-looking, in the decided Quiet Terminal
visual language, and gives later self-updates (#13/#15) a state object
to render quietly in chat instead of inventing a second mechanism.

## Goals

- A dedicated `SetupActivity` is the launcher entry whenever the app
  is not yet provisioned (bootstrap prefix missing/empty **or** no
  usable OpenCode binary). When provisioned, it forwards immediately
  to the host activity and finishes — zero added latency warm-start.
- The sequence renders a **backend-owned structured provisioning
  state** (not Activity state, not freeform status strings): phase,
  determinate bytes/total for the download, paused/resuming sub-state.
  Rotation, activity recreation, and process death preserve it;
  process death resumes from the provisioner's persisted partials.
- `TermuxInstaller` loses its hardwired `ProgressDialog`: extraction
  reports progress through a callback into the same state. Staging,
  symlink handling, and second-stage behavior unchanged.
- Phase failures stay inside the sequence: network loss pauses on a
  resume state and continues automatically; checksum failure restarts
  the download phase; only local bootstrap corruption may stop on a
  readable error with a retry action. No escape hatch to terminal or
  chat when nothing usable exists (there is nothing to use yet).
- Later updates (previous version usable) do **not** enter the
  sequence: they publish into the same state object, rendered as
  quiet status by the chat surface (#14). This design builds the
  state + setup surface only.

## Non-goals

- In-chat progress/status rendering (#14, with the first-screen UI).
- Manifest consumption (#13) and bootstrap runtime updater (#15);
  this design only guarantees they can publish into the same state.
- Compose or any new UI dependency (plain framework Views, per
  first-screen design §4); custom fonts (system sans/mono only).
- Download notification progress (foreground-service notification
  unchanged), download speed/ETA guarantees (displayed only if the
  rolling estimate is stable — builder's call, see Risks).
- Stripping the terminal host or building any chat UI. The setup
  handoff target is whatever the host activity is when this lands
  (today `TermuxActivity`); swapping it later is a one-line intent
  change owned by the first-screen project.

## Anti-goals

- A spinner-only or logcat-only provisioning path surviving anywhere.
- Activity-owned progress state that dies on rotation/process death.
- Blocking chat during later updates when a previous version works.
- A second progress mechanism (dialogs, toasts) alongside the state.

## Constraints

- Quiet Terminal tokens from the first-screen design: bg `#1d1c18`,
  raised `#27261f`, line `#35332b`, ink `#e2dfd2`, mute `#9b978a`,
  leaf `#a3b588` (primary/progress/done), clay `#d0a868`
  (paused/waiting), bad `#d58a7c` (failed). System sans for UI text,
  system monospace for byte counts. Targets ≥44dp, safe-area insets,
  reduced-motion respected (no pulse animation when reduced).
- arm64 / targetSdk 28 /
  `dev.samura` identity unchanged (ticket #9).
- Builds/tests in CI only (owner rule): GitHub Actions on
  `dunecache/samura-app`; on-device verification is the manual gate.
- Bootstrap extraction totals are not knowable upfront (sequential
  zip stream in `TermuxInstaller`), so that phase is indeterminate
  by necessity; download totals are known (`Content-Length`).

## Approaches considered

1. **Dedicated SetupActivity + backend-owned state (chosen).**
   Launcher routes through setup only when unprovisioned; the
   service-owned state object feeds both the setup screen now and
   quiet chat status later. `TermuxInstaller` gains a progress
   callback; provisioner progress becomes structured.
   *Trade-off:* new activity + routing + installer signature change,
   in exchange for lifecycle-clean, resumable, reusable state.
2. **Setup content inside the future first-screen activity
   (rejected).** One activity morphing setup→chat, but gated on the
   whole first-screen project (unbuilt, its design unapproved);
   bootstrap/download stay spinner-and-logcat until then.
3. **Quiet overlay dialog on today's `TermuxActivity` (rejected).**
   Fastest, but the terminal host is slated for replacement and
   Activity-tied state fights exactly the rotation/process-death
   moments this UI exists for.

## The design

### 1. Provisioning state (backend-owned)

A single observable state object lives in the service layer
(`TermuxService` composition, beside `SamuraBackend`), e.g.:

```java
enum Phase { BOOTSTRAP, OPENCODE_DOWNLOAD, PREPARING, READY, FAILED }
final class ProvisioningState {
    Phase phase;
    long bytesDownloaded;   // download phase; -1 unless DOWNLOADING
    long totalBytes;        // -1 unknown
    boolean paused;         // waiting for network / backing off
    String detail;          // short human line for the mute row
    boolean retryable;      // FAILED only: show retry action
    // listeners notified on change (main-thread marshalled by UI)
}
```

- Writers: the bootstrap installer callback (phase BOOTSTRAP,
  entry-count detail), `BinaryProvisioner` progress + result
  (DOWNLOAD → PREPARING, paused during its retry backoff), and
  `SamuraBackend` (READY only after a successful `initialize` —
  a verified-but-unrunnable binary is not "ready"). Routing exits
  the sequence on the READY *state*, never on a stamp check alone:
  a stamp-valid binary whose spawn/initialize keeps failing stays
  in the sequence (bounded, §4) rather than being forwarded into
  the host. Warm relaunch therefore shows a brief PREPARING until
  the first initialize succeeds — honest, and normally seconds.
- Snapshot-on-subscribe: a newly appearing screen immediately
  receives the current state, then deltas. This replaces the
  freeform-string guessing for provisioning (existing `onStatus`
  contract for prompts/permissions untouched).
- Emission throttling for byte progress (≤ ~10/s) is the publisher's
  job; speed/ETA smoothing is UI-side display math (see Risks).

### 2. SetupActivity and routing

- `SetupActivity` becomes the `MAIN/LAUNCHER` entry (plain Views,
  one layout). On create it subscribes to the state and renders:
  wordmark, "Setting up" title, three steps (Bootstrap / OpenCode /
  Ready) with done/active/upcoming marks, a thin determinate track
  during download (indeterminate calm treatment during extraction),
  monospace `73 / 117 MB` beside the bar, one muted context line
  ("Resumes automatically if the connection drops" /
  "Waiting for connection…" in clay while paused).
- Routing is state-driven, evaluated on create and on every READY
  transition: forward to the host activity and `finish()` only
  when the state reaches READY (§1). Partial states (prefix
  present, binary missing) enter mid-sequence with Bootstrap
  already checked; a stamp-valid binary still initializing enters
  at PREPARING.
- Ordering with the service: `SetupActivity` runs the installer
  first (BOOTSTRAP phase), and only then ensures the service/backend
  is started for the download phases — no race between extraction
  and second-stage/provisioning. Warm relaunch (service already
  running, state READY) skips straight through.
- TalkBack: phase changes and download completion announced;
  percent milestones throttled (builder settles cadence). FAILED
  shows two quiet text actions, "Try again" (≥44dp) and "Exit"
  (fatal local failures must remain escapable even though the
  success path has no escape hatch).

### 3. Installer and provisioner changes (minimal seams)

- `TermuxInstaller.setupBootstrapIfNeeded` gains a progress
  callback (extracted-entry count + phase edges); the
  `ProgressDialog` path is deleted, not dual-kept. Its current
  `Activity` parameter narrows to `Context` if callers allow
  (builder's call).
- Bootstrap error ownership (builder-check resolution):
  extraction failures go to the FAILED state + Try again (§4),
  replacing today's retry `AlertDialog` for install-launched
  flows — no duplicate retry surfaces. Pre-flight fatal errors
  (non-primary user, inaccessible files directory) keep today's
  dialogs/exit behavior and crash-report notification unchanged;
  they are app misconfiguration, not provisioning phases.
- `BinaryProvisioner` progress (`ProgressListener`, already
  cumulative bytes/total from the #11 core) is additionally mapped
  into the structured state by its production wiring, without
  changing the `Downloader` contract or outcome semantics
  (previous-version fallback, prune-after-initialize unchanged).
- `SamuraBackend` remains the only spawn/supervision owner; setup
  never spawns processes itself.

### 4. Failure and resume behavior inside the sequence

| Situation | Sequence behavior |
|---|---|
| Network lost mid-download | Paused sub-state (clay "Waiting for connection…"); provisioner's persisted `.part` retained; auto-resume on reconnect/backoff — never an error exit |
| Process death mid-download | Relaunch re-enters sequence at download phase; Range-resume continues from partial (status shows true cumulative %) |
| Rotation / activity recreation | State replays from snapshot; no restart of any phase |
| Checksum mismatch | Download phase restarts from scratch (poisoned partial already discarded by provisioner); context line says verifying failed, retrying. After 3 consecutive checksum failures → FAILED (retryable); Try again evicts partial+sidecar and restarts the download |
| Spawn/`initialize` keeps failing | Backend retry/backoff continues in PREPARING; after 5 consecutive failed spawn cycles → FAILED (retryable). Try again resets the respawn cycle (no binary eviction — the binary is SHA-verified; eviction would not help a working binary fail initialize) |
| Terminal provisioner conditions (API < 28, insufficient space, invalid pin) | FAILED (retryable) with the cause in the detail line; Try again re-runs the check (conditions may have changed, e.g. space freed) |
| Repeated non-bootstrap failure endgame | Bounded by the rows above: nothing retries silently forever inside the sequence. Network pauses never count toward failure bounds |
| Bootstrap extraction failure | FAILED phase (bad color), readable detail, "Try again" clears staging and re-runs extraction |
| Previous version exists (later updates) | Sequence not entered at all; state publishes quietly for chat (#14) |

## Verification criteria (exit conditions)

1. Fresh install: launcher opens the setup sequence, not the
   terminal; bootstrap step completes, download step shows true
   cumulative progress, READY hands off to the host activity.
2. Warm relaunch: no sequence visible (immediate forward), no
   network traffic for the binary (stamp hit).
3. Kill -9 mid-download → relaunch resumes (progress starts above
   0%); airplane-mode pause shows the waiting state and resumes on
   reconnect without tap.
4. Rotation during each phase: sequence intact, no phase restart.
5. Unit tests (CI): state mapping from provisioner progress
   (incl. paused transitions), snapshot-on-subscribe, routing
   predicate (provisioned → forward; each partial state → sequence).
6. Installer callback: extraction still produces a working prefix
   (existing bootstrap/second-stage on-device checks still pass);
   no `ProgressDialog` remains in the installer.
7. Bounded failures: forced repeated checksum failure and forced
   initialize failure each land in FAILED with working Try again;
   a stamp-valid but initialize-failing binary is never forwarded
   to the host.

## Risks and open builder decisions

- **Speed/ETA honesty:** rolling estimates on mobile networks jump;
  showing a confident ETA that then slips fights the "quiet"
  brief. Builder may show bytes/total only — either is acceptable,
  do not fake precision.
- **Extraction progress granularity:** entry-count-only detail can
  look stalled on large single files; acceptable under an
  indeterminate treatment. Do not add zip pre-scans just for a %.
- **Installer signature change blast radius:** other callers
  (failsafe paths) must keep working; builder settles whether the
  callback is a new overload or a changed signature.
- **State ownership location** (`TermuxService` vs a small
  dedicated holder it owns) and emission throttling mechanics are
  builder's calls, provided snapshot-on-subscribe and main-thread
  delivery hold.
- **First-screen sequencing:** if that project lands first, the
  handoff target changes from `TermuxActivity` to the chat
  activity; routing must reference the host abstractly (one
  constant/intent helper), not a hardcoded class name scattered
  through setup code.

## What this leaves to the builder

Exact class layout, layout XML structure and dp values, callback
signatures, TalkBack cadence, and the ready→host transition
animation (fade respects reduced-motion). Everything in §§1–4
marked builder detail is theirs, provided §Verification passes.
