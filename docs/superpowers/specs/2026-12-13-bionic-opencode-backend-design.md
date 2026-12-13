# Samura bionic OpenCode backend — design

**Date:** 2026-12-13
**Status:** Draft, awaiting approval
**Size:** Project (full design doc)
**Supersedes:** the musl/proxy/overlay parts of
`2026-12-13-acp-backend-restructure-design.md` (§§2, 4–5 overlay/env/proxy
mechanics) and the "deferred spike" note in
`2026-12-13-first-screen-design.md` §3 (row "Hope2333 native bionic binary
swap"). The ACP backend surface, session registry, no-PTY posture, and
first-screen UI plan are unchanged.

## Intent and why

The shipped backend design runs OpenCode through a fragile side-stack:
a 231 MB musl binary baked into the bootstrap overlay, executed via a
patched `PT_INTERP`, plus a Python DNS proxy child on port 18080 and a
prebuilt-only `libresolvefix.so` preload of unknown provenance. That
stack exists only because musl DNS does not work on Android.

Hope2333's `opencode-termux` publishes a native **bionic** OpenCode
(v2 line, Android API ≥ 28, ~66–83 MB) that runs with zero glibc/musl
dependencies and uses Android's resolver directly. Adopting it deletes
the entire side-stack: no musl loader/libs, no `proxy.py` child, no
preload, no proxy env. The backend then supervises exactly **one**
child process instead of two, and OpenCode updates become a pin bump +
republish instead of a bootstrap rebuild.

Distribution model (owner-picked): CI fetches and repacks Hope's
single-binary-package at build time into a clean downloadable archive;
the app downloads it into its own storage at first startup
(YTDLnis-style), verifies it, and spawns it from there. The binary is
not bundled in the APK.

## Goals

- Backend spawns Hope's native bionic `opencode acp` over stdio from
  app-private storage (`<files>/opencode/versions/<ver>/bin/opencode`),
  supervised exactly as today (service-owned, restart-with-backoff,
  startup sweep kills stale samura children only).
- At startup, if the pinned binary is not already installed and
  verified, the backend downloads it, checks SHA-256, extracts it
  (preserving the `bin/` + `lib/opencode/` layout the binary's
  `$ORIGIN/../lib/opencode` RUNPATH needs), marks it executable, and
  only then spawns it. Existing installs skip the download.
- `samura-packages` CI owns the Hope→Samura repack: fetch one pinned
  upstream release asset, verify against upstream `SHA256SUMS.txt`,
  extract binary + shim, republish a platform-neutral zip + checksum
  as a GitHub release asset. The app never parses `.deb`/xz on-device.
- Delete the musl stack from the backend: `ProxyManager` (child,
  monitor, port-18080 health loop), musl/proxy env construction,
  `libresolvefix` preload, musl sweep tokens, and the captured
  `overlay/musl/`, `overlay/libresolvefix.so`, `overlay/proxy.py`
  artifacts.
- Keep the proven surface unchanged: `AcpTransport`, `AcpClient`
  contract, `SessionRegistry`, `ManagedProcess`, `BackendListener`,
  `TermuxService` binder API (`samuraNewSession/LoadSession/...`).
  The first-screen UI work proceeds on top unaffected.

## Non-goals

- Shipping the binary inside the APK or bootstrap (startup download
  is the model; the bootstrap-overlay build from the restructure
  plan is cancelled before it was ever built — no
  `add-opencode-overlay.sh` exists in `samura-packages` today).
- Auto-updating to "latest Hope release" at runtime. The app carries
  a pinned version + URL + SHA-256; bumps are deliberate.
- Removing `python` from the 21 bootstrap seeds, although the proxy
  was its only backend consumer. Bootstrap slimming is a separate
  follow-up (avoids coupling this migration to a bootstrap rebuild).
- Automatic rollback to a previous OpenCode version if a new pin
  fails `initialize` (see Risks).
- Changing applicationId/targetSdk (Task 3 of the restructure plan
  still governs `dev.samura` / targetSdk 28); this design is
  applicationId-agnostic because all paths derive from the app's
  files dir.

## Anti-goals

- Executing a partially downloaded or hash-mismatched binary, ever.
- Killing stock Termux's own `opencode` (a user may have Hope's
  package installed there) — sweep matching stays on samura's exact
  runtime paths.
- Letting an upstream layout change reach devices silently: CI
  asserts the extracted layout and fails loudly instead of publishing
  a broken repack.
- Reintroducing a second supervised child for this migration.

## Constraints

- Hope's current release (`Push261128`, verified 2026-12-13) ships
  **no raw-binary asset**: `opencode_2.3.2_aarch64.deb` (Termux apt
  format, ~83 MB) and `.pkg.tar.xz` equivalents, plus
  `SHA256SUMS.txt`. The v2 native deb installs
  `$PREFIX/bin/opencode` plus `$PREFIX/lib/opencode/libopencode-crhandler.so`
  (a seccomp/PLT shim the hardened binary needs, found via
  `DT_RUNPATH $ORIGIN/../lib/opencode`). "Single binary" therefore
  means: extract those two files, preserve their relative layout.
- Target baseline is Android API ≥ 28 (Hope binary requirement;
  matches the reference device and targetSdk 28 posture). On older
  Android the backend must report "unsupported" via `onStatus`, not
  crash on exec/load failure.
- The musl spike fixtures (`spike/fixtures/`, v2.2.2) may not match
  the bionic v2.3.2 ACP dialect. Protocol params are re-verified
  against the bionic binary before the musl stack is deleted (see
  Spike gate).
- App builds/tests stay CI-only (`dunecache/samura-app` GitHub
  Actions); on-device verification is the existing manual gate.
- `INTERNET` permission already exists in the app manifest.
- Exec from app-private files works under the targetSdk-28 sideload
  posture (same constraint as today's bootstrap children).

## Approaches considered

1. **CI-pinned repack + startup download (chosen).**
   `samura-packages` CI fetches the pinned Hope deb, verifies it
   against `SHA256SUMS.txt`, extracts `bin/opencode` +
   `lib/opencode/libopencode-crhandler.so`, and publishes
   `opencode-<ver>-aarch64.zip` + `SHA256SUMS` on a
   `samura-packages` release tagged `opencode-bionic-<ver>`. The app
   carries pinned `BuildConfig` values (version, URL, SHA-256) and a
   new `BinaryProvisioner` downloads/verifies/extracts at startup.
   Zip (not deb/xz) because `java.util.zip.ZipInputStream` is
   platform-built-in — no on-device tar/xz parser and no bootstrap
   tool dependency for provisioning.
   *Trade-off:* one small CI job to own; in exchange the app has a
   single, hash-pinned, layout-asserted artifact and an upstream
   break cannot reach users without a deliberate pin bump.
2. **App downloads Hope's deb directly at runtime (rejected).**
   Requires on-device deb/`ar`+xz extraction (no pure-Java xz path),
   couples startup to Hope's rolling `PushYYMMDD` release layout,
   and repeats layout assumptions in Kotlin.
3. **Bundle the binary in the APK at build time (rejected).**
   CI-approved artifact embedded in the APK: offline first launch
   works, but APK grows ~83 MB and every OpenCode bump ships a new
   APK. Contradicts the chosen startup-download model.

## The design

### 1. Spike gate (before any deletion)

Time-boxed, throwaway (under `spike/`), mirroring the musl spike:

- Fetch the pinned Hope deb (same asset CI will use), extract
  `bin/opencode` + shim to a temp prefix on the reference Termux.
- Adapt `spike/probe_acp.py` to spawn it directly with the proposed
  samura bionic env (no proxy vars, no preload, `HOME`/`PREFIX`
  pointed at a scratch samura-like layout, `SHELL` = bootstrap bash).
  No explicit loader: plain exec.
- Record `spike/fixtures-bionic/`: `initialize`, `session/new`,
  `session/load`, prompt streaming, permission approve **and** deny,
  unauthenticated error shape. Verify a shell-tool prompt can run
  `bash`/`git`/`rg` from the bootstrap PATH, and that loading a
  musl-created session either works or fails readably (session
  incompatibility is acceptable; load failure already falls back to
  `session/new`).
- **Exit rule:** if ACP params/results match the existing fixtures,
  `AcpClient` is untouched. If they drifted, update `AcpClient` +
  fixtures in this project first. If `acp` hangs/crashes headless in
  the samura prefix layout, stop and report — the musl stack is
  deleted only after this gate passes.

### 2. CI repack (samura-packages)

- New `scripts/repack-hope-opencode.sh` + manual-dispatch workflow
  `.github/workflows/opencode-bionic-release.yml` (inputs: Hope
  release tag, e.g. `Push261128`; OpenCode version, e.g. `2.3.2`).
- Steps: download `opencode_<ver>_aarch64.deb` and `SHA256SUMS.txt`
  from the pinned Hope release → verify the deb's SHA-256 → extract
  the deb (`dpkg-deb -x` on the runner) → map
  `data/data/com.termux/files/usr/{bin/opencode,lib/opencode/libopencode-crhandler.so}`
  to zip entries `bin/opencode` and `lib/opencode/libopencode-crhandler.so`
  (mode 0755 for the binary) → assert the result (binary is an
  aarch64 ELF; `readelf -d` shows the shim in `DT_NEEDED`/`RUNPATH`
  iff the shim is shipped; zip-slip-safe fixed entry names) →
  publish zip + `SHA256SUMS` as release `opencode-bionic-<ver>` in
  `dunecache/samura-packages` (workflow `contents: write`).
- Any assertion failure aborts the workflow without publishing.
- Bumping OpenCode later = dispatch with new tag/version, then update
  the three pinned values in `samura-app` (see §3) in the same change
  that references the new release.

### 3. App provisioning (samura-app backend)

New pure-Java `BinaryProvisioner` in
`app/app/src/main/java/com/termux/app/backend/`, no Android/View
dependencies, JVM-testable like the existing backend classes:

- **Config (injected):** OpenCode version, download URL, expected
  SHA-256 of the zip, runtime root dir. Production wiring builds it
  from `BuildConfig` fields added in `app/build.gradle`
  (`SAMURA_OPENCODE_VERSION`, `SAMURA_OPENCODE_URL`,
  `SAMURA_OPENCODE_SHA256`); tests inject fictional values.
- **On-disk layout:**
  `<files>/opencode/versions/<version>/bin/opencode`,
  `.../lib/opencode/libopencode-crhandler.so`, `.../stamp.txt`
  (version + zip SHA-256), plus `<files>/opencode/current.txt`
  naming the active version. Versioned dirs make replacement atomic:
  extract to `staging-<unique>/`, verify, `chmod 0755` the binary,
  write stamp, rename into `versions/<version>/`, then update
  `current.txt`. A crashed/interrupted provision leaves only staging
  debris, which the next run deletes.
- **`ensureInstalled()` semantics:**
  - Stamp matches the pin and binary+shim exist → return path
    immediately (no network on warm start).
  - No usable install → download to staging (progress reported via
    the existing `onStatus` callback at coarse steps), verify
    SHA-256 of the downloaded zip **before** extraction, extract
    with zip entries confined to the staging dir (zip-slip guard,
    size sanity bound), verify the extracted binary exists, make
    executable, stamp, swap current.
  - Hash mismatch, truncated download, or layout assertion failure →
    fail with a readable status; never spawn. Any pre-existing
    working install (older pin) is left untouched and used as-is,
    with a status noting the update failed (offline app upgrades
    must not brick the backend).
  - Android production wrapper checks `Build.VERSION.SDK_INT >= 28`
    and free space (StatFs) before downloading; failure is a status,
    not an exception out of the backend.
  - Download uses `HttpURLConnection` (no new dependency), connect/
    read timeouts, follows the GitHub release redirect. No resume in
    v1: a failed transfer restarts from zero on the next attempt,
    gated by the backend's existing backoff (download failures must
    not tight-loop a metered connection — builder keeps the retry
    floor for provisioning failures at ≥60 s).
- **Cleanup:** once `initialize` succeeds against the current
  version, `SamuraBackend` asks the provisioner to prune other
  version dirs, bounding storage to one binary (~200 MB worst case
  during a switch, one version at steady state).

### 4. Backend restructure (samura-app)

- `SamuraBackend` composition drops `ProxyPort` entirely.
  `create(...)` gains the `BinaryProvisioner` (or its config +
  runtime root). `start()` order becomes: startup sweep →
  bootstrap second stage → `ensureInstalled()` → spawn acp →
  `initialize` → load-or-new session. The acp watcher/respawn path
  re-runs `ensureInstalled()` before each spawn (warm path is a
  stamp check) and prunes old versions after a successful
  `initialize` (§3).
- `RealAcpHandle` spawns the provisioner's resolved binary path
  (`.../versions/<ver>/bin/opencode acp`) directly — kernel/bionic
  loader, no musl, no `PT_INTERP` patch.
- `EnvBuilder`: `openCodeEnv`/`proxyEnv` musl+proxy surface deleted.
  The acp child gets the plain bionic env (today's `bionicEnv`):
  base vars only — crucially **no** `LD_PRELOAD`, **no**
  `HTTP_PROXY`/`HTTPS_PROXY`, **no** `NODE_OPTIONS` dns flag, and
  `LD_LIBRARY_PATH` stays the bootstrap lib dir (the binary finds
  its shim via `$ORIGIN/../lib/opencode`). `SHELL`, cert vars, HOME/
  PREFIX/TMPDIR unchanged. Whether `python` stays in the bootstrap
  is out of scope (§Non-goals).
- `StartupSweep`: matching narrows to the provisioner's runtime
  paths — argv[0] exactly under
  `<files>/opencode/versions/*/bin/opencode`. All `proxy.py` /
  `proxy-watchdog.sh` / `opencode-v2-musl.bin` tokens removed.
  Stock Termux installs (any runtime) can never match.
- `TermuxService`: builds the provisioner config from `BuildConfig`
  and passes it into `SamuraBackend.create(...)`; the existing
  background-thread start (`samura-backend-start`) already keeps the
  download off the main thread. Binder API and listener forwarding
  unchanged.
- **Deleted:** `ProxyManager.java`, musl/proxy branches of
  `EnvBuilder`, and their tests (`ProxyManagerTest`).
  `overlay/musl/`, `overlay/libresolvefix.so`, `overlay/proxy.py`
  removed from this repo after the spike gate (§1) passes (git
  history retains them; the musl binary itself was never tracked).

### 5. Session/data compatibility

OpenCode state lives under `$HOME/.local/share/opencode` and is not
touched by provisioning. Musl-era sessions may or may not load under
bionic 2.3.2 — the spike (§1) records which; either way a failed
`session/load` already degrades to a fresh session in
`SamuraBackend.loadOrNew`, and user project files are never deleted
by a version switch.

## Verification criteria (exit conditions)

1. Spike gate (§1) recorded: fixtures-bionic captured, ACP contract
   confirmed or `AcpClient` updated to match, unauthenticated prompt
   surfaces as a readable status (never a hang/crash).
2. CI repack workflow dispatched for the pinned version publishes
   zip + `SHA256SUMS`; a deliberately corrupted/mis-laid-out input
   fails the workflow without publishing (assertions in §2).
3. Fresh install, first launch: status shows download progress →
   hash verified → binary extracted under `<files>/opencode/` →
   `acp ready`. Second launch: no download (stamp hit, unit-proven).
4. On-device prompt streams `agent_message_chunk` updates; a
   permission request can be approved and denied; a shell-tool
   prompt runs bootstrap `bash`/`git`/`rg`.
5. Offline/corrupt-path behaviour: with the download URL unreachable,
   first launch reports a readable retry status and spawns nothing;
   with a previous version installed, it runs the previous binary.
   Hash-mismatch download (unit test with a fake downloader) never
   swaps `current.txt`.
6. Kill-app mid-download and mid-prompt: relaunch resumes cleanly
   (staging debris ignored), sweep kills only samura's bionic acp —
   a stock-Termux `opencode` process is untouched (`ps` check).
7. No leftover stack: `grep` finds no `ProxyManager`,
   `libresolvefix`, `18080`, or `opencode-v2-musl` references in app
   backend sources; `ps` on device shows exactly one samura child.

## Risks and open builder decisions

- **Bionic `acp` behaviour in the samura prefix is unproven**
  (no in-repo evidence; Hope's README covers TUI use in stock
  Termux). This is the spike gate (§1); failure there stops the
  migration before any deletion.
- **RUNPATH/shim variance across Hope versions:** CI asserts the
  `DT_NEEDED`/`RUNPATH` ↔ shim relationship per published asset;
  if a future asset drops the shim or changes RUNPATH, the workflow
  must fail, not adapt silently.
- **No automatic rollback:** if a new pin installs but fails
  `initialize` repeatedly, the operator fix is a new pin (or
  re-dispatch of the previous release asset, whose zip remains
  published) and an app change; the previous version dir is pruned
  only after a successful `initialize` (§3), so manual recovery
  stays possible without data loss.
- **Storage:** ~83 MB download, ~180–230 MB extracted; during a
  version switch both may coexist. Free-space check (§3) gates the
  download; pruning bounds steady state to one version.
- **Metered/offline first launch:** no binary, no backend — status
  + backoff retry only. Bundling a fallback binary in the APK was
  rejected (approach 3); accepted for sideload distribution.
- Builder's calls: exact progress-status wording/throttling, retry
  floor mechanics for provisioning failures, `current.txt` vs
  symlink representation, and class layout (`BinaryProvisioner`
  internals, extraction helper). None of these change the contract
  above.

## What this leaves to the builder

Implementation sequencing across the three repos (`samura`,
`samura-packages`, `samura-app`), the repack script/workflow
internals, provisioner/test seams (fake downloader, temp dirs, zip
fixtures generated in-test), and the `design`→plan task breakdown.
Everything marked builder detail above is theirs to settle provided
§Verification still passes.

## Tickets

Parent: https://github.com/dunecache/samura/issues/1
(01 spike gate #2 → 02 CI repack #3 ∥ 03 provisioning #4 → 04 backend switch
#5 → 05 musl/proxy deletion #6 → 06 on-device verification #7; 02∥03 parallel.)
