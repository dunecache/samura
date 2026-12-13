# Samura ACP Backend Restructure Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Rebuild the Termux fork as `dev.samura` with a stripped custom bootstrap and a backend that owns one PTY-less `opencode acp` subprocess (plus its Python proxy), driven by a throwaway debug driver UI.

**Architecture:** Forked termux-packages builds an aarch64-only bootstrap (21 seed packages, new prefix, musl/OpenCode overlay) published as GitHub releases. Forked termux-app (targetSdk 28, terminal modules deleted) runs a foreground service that spawns `proxy.py` (port 18080) and one `opencode acp` process via its bundled musl loader, speaking NDJSON JSON-RPC over pipes; OpenCode sessions live inside that process and are tracked by a small registry.

**Tech Stack:** termux-packages (bash/Docker/GitHub Actions), termux-app (Java, Gradle, Android SDK), ACP/NDJSON over stdio, musl loader + `libresolvefix.so` preload, Python `proxy.py` (unchanged logic).

**Spec:** `docs/superpowers/specs/2026-12-13-acp-backend-restructure-design.md`

## Global Constraints

- applicationId `dev.samura`; prefix `/data/data/dev.samura/files/usr`; `targetSdkVersion` 28; arm64 only; own signing key deferred (development builds only until release keystore exists).
- Bootstrap built with `--architectures aarch64`, **without** `--android10`; published as releases of `github.com/dunecache/samura-packages`.
- 21 bootstrap seed packages, exactly: `bash, dash, coreutils, diffutils, findutils, grep, sed, tar, gzip, procps, libbz2, termux-core, termux-exec, ca-certificates, git, ripgrep, patch, unzip, python, util-linux, apt`. Dependencies are auto-built closure; never hand-listed.
- Remove `termux-tools` from `TERMUX_PKG_DEPENDS` in `packages/bash/build.sh` or its closure re-enters the bootstrap.
- apt ships with no enabled sources.
- OpenCode binary v2.2.2, 231 MB, SHA256 of upstream `cli-linux-arm64-musl-2.2.2.tgz` is `252250bb9fbbf15844855a1a940b1ff424b925e2b07b63f6855ecbf809ed5ddb`; musl libs live under `$PREFIX/libexec/opencode/lib/` (never `$PREFIX/lib`); loader invoked explicitly (PT_INTERP ignored).
- Samura proxy port is **18080** (`PROXY_PORT` env; one hardcoded `127.0.0.1:8080` self-check string adjusted in the overlay copy of `proxy.py`). Stock Termux proxy on 8080 must be able to coexist.
- No PTY anywhere: no `:terminal-emulator`, no `:terminal-view`, no process spawned under a pseudo-terminal.
- Backend must tolerate a credential-less HOME: unauthenticated `initialize`/`session/new` succeed, auth errors on prompt surface verbatim, backend never crashes on them. Test credentials are never shipped in the APK.
- Code packages in the app fork stay `com.termux.*` (only `applicationId` and `TERMUX_APP_PACKAGE` change) to keep the fork diff minimal.
- Layout: this repo (`samura/`) holds spec/plan/spike; clones live at `samura/packages/` (dunecache/samura-packages) and `samura/app/` (termux-app fork), each its own git repo, gitignored by the parent repo.

## Review Focus

- **Unauthenticated prompt** — fresh HOME, no provider: user expects a readable auth error in the driver and a live backend; never a crash or silent hang. (Task 6 unit test, Task 9 manual run.)
- **Permission request while no driver is foreground** — request must queue in the registry, a service notification must appear, and answering later (agent-supplied options, exactly once) must unblock the agent. (Task 6, Task 8.)
- **ACP process killed mid-prompt (`kill -9` of the app)** — pending requests fail cleanly, startup sweep kills stale samura acp/proxy by exact cmdline before respawn, active session reloads; stock Termux's identically-named processes are never touched. (Task 4, Task 7, Task 9.)
- **Unknown or malformed ACP lines** (stdout banner, unknown `session/update` variant) — logged and ignored; reader thread and pending requests survive. (Task 6.)
- **Proxy dies mid-prompt, or port 18080 already occupied by a non-samara process** — ProxyManager restarts only its own proxy, never mistakes stock 8080 for healthy, and prompt failure surfaces as an error instead of an infinite hang. (Task 5, Task 9.)

## File Structure

This repo (`samura/`):
- Create: `spike/probe_acp.py` — throwaway ACP probe against the reference device binary.
- Create: `spike/fixtures/*.json` — recorded ACP request/response pairs (initialize, session/new, session/load, prompt, permission result shape).
- Create: `spike/GOLDEN_ENV.txt` — wrapper's complete export list + values.
- Create: `overlay/musl/ld-musl-aarch64.so.1`, `overlay/musl/libstdc++.so.6.0.34`, `overlay/musl/libgcc_s.so.1`, `overlay/libresolvefix.so` — small captured binaries (provenance: reference device; `libresolvefix` source recovery is a named follow-up).
- Modify: `.gitignore` — ignore `app/`, `packages/`, `overlay/opencode-v2-musl.bin` (231 MB; fetched in CI by SHA).

`samura/packages/` (dunecache/samura-packages clone):
- Modify: `scripts/properties.sh` — `TERMUX_APP_PACKAGE=dev.samura`.
- Modify: `scripts/build-bootstraps.sh` — replace `PACKAGES+=` block with the 21 seeds; call overlay step after `extract_debs`.
- Create: `scripts/add-opencode-overlay.sh` — copies staging inputs into `BOOTSTRAP_ROOTFS/$TERMUX_PREFIX/libexec/opencode/` with modes; adjusts proxy self-check string to 18080.
- Modify: `packages/bash/build.sh` — drop `termux-tools` from `TERMUX_PKG_DEPENDS`.
- Create: `.github/workflows/bootstrap-release.yml` — Docker build aarch64 only, SHA256SUMS, GitHub release upload.

`samura/app/` (termux-app fork clone):
- Modify: `settings.gradle` — remove `:terminal-emulator`, `:terminal-view`.
- Modify: `app/build.gradle` — `applicationId "dev.samura"`, targetSdk 28, arm64 only; bootstrap download points at `dunecache/samura-packages` release asset.
- Modify: `shared/.../TermuxConstants.java` — `TERMUX_APP_PACKAGE = "dev.samura"` (paths derive from it).
- Modify: `shared/.../TermuxInstaller.java` — second stage via pipe subprocess; overlay version refresh.
- Delete: activities/services for Settings, Help, Report, FileReceiver, RunCommand (+ manifest entries).
- Create: `app/src/main/java/com/termux/app/backend/EnvBuilder.java` — per-child-type env maps.
- Create: `app/src/main/java/com/termux/app/backend/ManagedProcess.java` — ProcessBuilder wrapper (spawn, line listeners, destroy).
- Create: `app/src/main/java/com/termux/app/backend/StartupSweep.java` — stale samura-child detection/kill.
- Create: `app/src/main/java/com/termux/app/backend/ProxyManager.java` — proxy spawn/health/restart (port 18080).
- Create: `app/src/main/java/com/termux/app/backend/AcpTransport.java` — NDJSON reader/writer, pending-request map.
- Create: `app/src/main/java/com/termux/app/backend/AcpClient.java` — initialize/new/load/prompt/cancel + permission registry.
- Create: `app/src/main/java/com/termux/app/backend/SessionRegistry.java` — sessionId/cwd/title store.
- Modify: `app/src/main/java/com/termux/app/TermuxService.java` — owns ProxyManager + AcpClient + registry; local binder API for the driver.
- Create: `app/src/main/java/com/termux/app/backend/BackendListener.java` — status/update/permission callbacks to driver.
- Replace: `TermuxActivity` hosting with a plain-Views debug driver (single activity, no Compose dependency added).
- Test: `app/src/test/java/com/termux/app/backend/*Test.java` — JVM unit tests per task.

---

### Task 1: Reference capture + ACP spike

**Files:**
- Create: `spike/probe_acp.py`
- Create: `spike/fixtures/*.json`, `spike/GOLDEN_ENV.txt`
- Create: `overlay/musl/*`, `overlay/libresolvefix.so`
- Modify: `.gitignore`

**Interfaces:**
- Produces: `fixtures/initialize.json` (exact protocolVersion + capabilities the binary accepts), `fixtures/session_new.json`, `fixtures/session_load.json`, `fixtures/prompt.json`, `fixtures/permission_result.json` (exact result shape for answering `session/request_permission`), `fixtures/unauthenticated_prompt.json` (error shape with no credentials). Tasks 6–7 consume these verbatim; do not guess ACP params anywhere downstream.

- [ ] **Step 1: Capture artifacts and golden env**

```bash
mkdir -p overlay/musl spike/fixtures
cp $PREFIX/lib/ld-musl-aarch64.so.1 $PREFIX/lib/libstdc++.so.6.0.34 $PREFIX/lib/libgcc_s.so.1 overlay/musl/
cp $PREFIX/lib/libresolvefix.so overlay/
grep -E '^export ' $PREFIX/bin/opencode > spike/GOLDEN_ENV.txt   # plus resolved values, annotated
sha256sum overlay/musl/* overlay/libresolvefix.so
```
Expected: files copied; `libstdc++.so.6.0.34` 2.7 MB; golden env lists every export the wrapper sets.

- [ ] **Step 2: Write the probe**

`spike/probe_acp.py`: spawns the binary exactly as the backend will — explicit musl loader, wrapper env (`LD_PRELOAD=libresolvefix.so`, proxy vars to a stock proxy already running on 8080 for the spike), pipes — then sends `initialize`, `session/new` (cwd `$HOME/tmp-acp-spike`, created), one `session/prompt` ("hi"), records every line both directions to fixture JSON files, then `session/cancel` and kill. Run it twice: once unauthenticated (fresh `HOME` dir), once with the reference HOME's auth copied in (test-only, deleted after).

- [ ] **Step 3: Run probe, verify, save fixtures**

Run: `python3 spike/probe_acp.py`
Expected: `initialize` response recorded; prompt either streams `agent_message_chunk` (authenticated run) or returns the recorded auth error (unauthenticated run); any stdout banner/framing surprises noted in fixtures header. If `session/load` params differ from assumptions, fixtures are the source of truth.

- [ ] **Step 4: Commit**

```bash
git add spike overlay .gitignore
git commit -m "spike: capture reference artifacts, golden env, ACP fixtures"
```
(`overlay/opencode-v2-musl.bin` stays gitignored in this repo; CI fetches it by SHA in Task 2.)

### Task 2: Bootstrap fork — prefix, 21 seeds, overlay, release workflow

**Files:**
- Clone: `packages/` from `github.com/dunecache/samura-packages`
- Modify: `packages/scripts/properties.sh`, `packages/scripts/build-bootstraps.sh`, `packages/packages/bash/build.sh`
- Create: `packages/scripts/add-opencode-overlay.sh`, `packages/.github/workflows/bootstrap-release.yml`
- Test: `packages/scripts/verify-bootstrap.sh`

**Interfaces:**
- Consumes: Task 1 `overlay/` staging inputs; upstream tarball `cli-linux-arm64-musl-2.2.2.tgz` fetched in CI and SHA256-verified.
- Produces: release asset `bootstrap-aarch64.zip` (+ `SHA256SUMS`) consumed by Task 3; zip layout `$PREFIX/libexec/opencode/{opencode-v2-musl.bin,proxy.py,lib/{ld-musl-aarch64.so.1,libstdc++.so.6,libgcc_s.so.1,libresolvefix.so}}` with executable modes.

- [ ] **Step 1: Write the failing verification**

`verify-bootstrap.sh` asserts on an extracted `bootstrap-aarch64.zip`: dpkg status contains exactly the 21 seeds (+ closure), `grep -rl "dev.samura" $PREFIX/etc/profile` hits, `grep -rl "com.termux/files" $PREFIX/bin $PREFIX/libexec` finds nothing, overlay files exist with modes, `proxy.py` contains `127.0.0.1:18080` and not `127.0.0.1:8080`, built with `-f` honored. Run against stock bootstrap → must FAIL.

- [ ] **Step 2: Patch the fork**

`properties.sh`: `TERMUX_APP_PACKAGE=dev.samura`. `build-bootstraps.sh`: replace the whole default `PACKAGES+=` block (incl. `apt` special-case and the "Additional" list) with the 21 seeds from Global Constraints; invoke `add-opencode-overlay.sh` after `extract_debs`. `packages/bash/build.sh`: remove `termux-tools` from `TERMUX_PKG_DEPENDS`. Keep `--android10` unused (workflow never passes it), so stock second-stage/`dpkg` metadata generation stays.

- [ ] **Step 3: Implement overlay script + workflow**

`add-opencode-overlay.sh`: verify+extract the upstream tgz by pinned SHA into staging, copy binary (0700) and **patch its `PT_INTERP` in place** (`com.termux`→`dev.samura`, equal length byte replacement, assert exactly one occurrence of `/data/data/com.termux/files/usr/lib/ld-musl-aarch64.so.1`) — spike-proven necessary: explicit loader invocation breaks the binary's standalone-server self-reexec; also copy the loader to `$BOOTSTRAP_ROOTFS/$TERMUX_PREFIX/lib/ld-musl-aarch64.so.1`; captured musl libs + `libresolvefix.so` into `lib/`; copy `proxy.py` with the 8080→18080 self-check replacement (`sed -i 's/127.0.0.1:8080/127.0.0.1:18080/'` on the copy only). Workflow: checkout, `./scripts/run-docker.sh ./scripts/build-bootstraps.sh --architectures aarch64 -f`, sha256sum, upload release assets. Cache Docker layer and `output/` debs keyed on seed list hash.

- [ ] **Step 4: Run build (CI or local Docker), verify**

Run: workflow dispatch (or local `./scripts/run-docker.sh ./scripts/build-bootstraps.sh --architectures aarch64 -f`), then `./scripts/verify-bootstrap.sh bootstrap-aarch64.zip`.
Expected: PASS — 21 seeds present, zero `com.termux/files` strings in bin/libexec, overlay complete, `bash --version` path present. Publish release with `SHA256SUMS`.

- [ ] **Step 5: Commit** (in `packages/` repo)

```bash
git add scripts packages .github && git commit -m "feat: dev.samura bootstrap, 21 seeds, opencode overlay, release workflow"
```

### Task 3: App fork skeleton — identity, strip terminal, consume bootstrap

**Files:**
- Clone: `app/` from `github.com/dunecache/samura-app` (Samura's termux-app fork, seeded from upstream `termux/termux-app` history; branch `feature/acp-backend`)
- Modify: `app/settings.gradle`, `app/build.gradle`, `shared/.../TermuxConstants.java`, manifests
- Delete: terminal modules' references, Settings/Help/Report/FileReceiver/RunCommand components
- Test: gradle build + `aapt2 dump badging`

**Interfaces:**
- Consumes: Task 2 release asset URL pattern.
- Produces: buildable app with `applicationId=dev.samura`, targetSdk 28, arm64-only, bootstrap zip fetched by the existing download task pointed at the samura-packages release. `TermuxConstants.TERMUX_APP_PACKAGE == "dev.samura"`.

- [ ] **Step 1: Failing check** — `./gradlew assembleDebug` on unmodified fork, then `aapt2 dump badging app-debug.apk | grep -E "package:|targetSdk"` → shows `com.termux`/28 (the "before" state). Record it.

- [ ] **Step 2: Identity + ABI changes**

`applicationId = "dev.samura"` (namespace/code packages stay `com.termux.*`), `targetSdkVersion 28`, `ndk { abiFilters "arm64-v8a" }`; bootstrap download config (find the existing download task in `app/build.gradle`) → samura-packages release asset, arm64 only — delete arm/armeabi/x86/x86_64 bootstrap handling. `TermuxConstants`: `TERMUX_APP_PACKAGE = "dev.samura"`.

- [ ] **Step 3: Strip terminal and external surfaces**

Remove `:terminal-emulator`/`:terminal-view` from `settings.gradle` and all references; delete Settings/Help/Report/FileReceiver activities, `RunCommandService`, plugin receivers and their manifest entries (one commit). TerminalSession creation call sites will not compile yet — that is expected; Task 7 rewires them. To keep this task independently green, stub session creation to throw `UnsupportedOperationException` behind the existing API until Task 7.

- [ ] **Step 4: Verify**

Run: `./gradlew assembleDebug && aapt2 dump badging app/build/outputs/apk/debug/app-debug.apk | head -5`
Expected: `package: name='dev.samura'`, `targetSdkVersion:'28'`, APK `lib/` contains only `arm64-v8a/libtermux-bootstrap.so`, build succeeds with stub.

- [ ] **Step 5: Commit** (in `app/` repo) `git commit -am "feat: dev.samura identity, targetSdk 28, strip terminal modules"`

### Task 4: Backend primitives — EnvBuilder, ManagedProcess, StartupSweep

**Files:**
- Create: `app/app/src/main/java/com/termux/app/backend/EnvBuilder.java`
- Create: `app/app/src/main/java/com/termux/app/backend/ManagedProcess.java`
- Create: `app/app/src/main/java/com/termux/app/backend/StartupSweep.java`
- Test: `app/app/src/test/java/com/termux/app/backend/EnvBuilderTest.java`, `StartupSweepTest.java`

**Interfaces:**
- Produces: `Map<String,String> EnvBuilder.baseEnv()`, `openCodeEnv(Map base)`, `proxyEnv(Map base)`, `bionicEnv(Map base)`; `ManagedProcess.start(List<String> argv, Map<String,String> env, File cwd, LineListener out, LineListener err)`, `writeLine(String)`, `destroyGracefully(long ms)`, `isAlive()`; `boolean StartupSweep.isSamuraCmdline(String cmdline, String libexecDir)`, `int StartupSweep.sweep(File procRoot, String libexecDir, int selfPid)`.

- [ ] **Step 1: Write failing tests**

`EnvBuilderTest`: base contains `SHELL=<prefix>/bin/bash`, `SSL_CERT_FILE=<prefix>/etc/tls/cert.pem`, `TMPDIR=$HOME/tmp`; openCode env has `LD_PRELOAD=…/libresolvefix.so`, `LD_LIBRARY_PATH` starting with `$PREFIX/libexec/opencode/lib`, `HTTP_PROXY=http://127.0.0.1:18080`, `NODE_OPTIONS=--dns-result-order=ipv4first`; proxy env has `PROXY_PORT=18080`, `PROXY_DEBUG=1`, and *no* `HTTP_PROXY`/`LD_PRELOAD`; bionic env has neither musl var. Diff against Task 1 `GOLDEN_ENV.txt` (every golden export present in exactly one of these maps). `StartupSweepTest`: matches `/data/data/dev.samura/files/usr/libexec/opencode/opencode-v2-musl.bin acp`, rejects `…/com.termux/…` twin and the stock proxy path.

- [ ] **Step 2: Run tests → FAIL** (`./gradlew :app:testDebugUnitTest`)

- [ ] **Step 3: Implement minimal classes**

`EnvBuilder` builds from `TermuxConstants` paths + `BuildConfig.VERSION_NAME` for `TERMUX_VERSION`; `TZ` from `TimeZone.getDefault().getID()`; `ANDROID_ROOT` preserved-or-`/system`. `ManagedProcess` wraps `ProcessBuilder` (no PTY, no shell), daemon reader threads invoking `LineListener`. `StartupSweep` scans `<procRoot>/*/cmdline`, NUL-split, exact-prefix match on samura `libexec/opencode`, `Process.killProcess`-equivalent via `Os.kill` guarded to own-uid pids, skips `selfPid`.

- [ ] **Step 4: Tests pass.** **Step 5: Commit** `feat: backend env builder, managed process, startup sweep`

### Task 5: ProxyManager

**Files:**
- Create: `app/app/src/main/java/com/termux/app/backend/ProxyManager.java`
- Test: `app/app/src/test/java/com/termux/app/backend/ProxyManagerTest.java`

**Interfaces:**
- Consumes: Task 4 `EnvBuilder.proxyEnv(...)`, `ManagedProcess`.
- Produces: `ProxyManager(File prefix, Map<String,String> baseEnv)`, `synchronized void ensureRunning()` (spawn if port closed, then wait ≤5 s for listen), `boolean isPortOpen()` (loopback connect to 127.0.0.1:18080, 1000 ms), `void startMonitor()`/`stop()` (60 s loop mirroring watchdog: check → restart, 1 MB log rotation), `static final int PORT = 18080`.

- [ ] **Step 1: Failing tests** — with a real `ServerSocket` on an ephemeral port injected: `isPortOpen()` false→true transitions; `ensureRunning()` spawns via a fake `ManagedProcess` factory seam (constructor-injected `ProcessFactory`) and is idempotent when already open; never dials 8080.

- [ ] **Step 2: Run → FAIL.** **Step 3: Implement** per Interfaces (monitor thread polls `isPortOpen`, restarts own child only — tracked handle, no `pkill`; stdout/stderr → `$TMPDIR/proxy.log` append via `ManagedProcess` redirection to file). **Step 4: Pass.** **Step 5: Commit** `feat: ProxyManager owns proxy.py on 18080`

### Task 6: ACP transport + client + session registry

**Files:**
- Create: `app/app/src/main/java/com/termux/app/backend/AcpTransport.java`
- Create: `app/app/src/main/java/com/termux/app/backend/AcpClient.java`
- Create: `app/app/src/main/java/com/termux/app/backend/SessionRegistry.java`
- Create: `app/app/src/main/java/com/termux/app/backend/BackendListener.java`
- Test: `app/app/src/test/java/com/termux/app/backend/AcpTransportTest.java`, `AcpClientTest.java`, `SessionRegistryTest.java`

**Interfaces:**
- Consumes: Task 1 fixtures (exact params/results), Task 5 `PORT`.
- Produces: `AcpTransport(InputStream, OutputStream)` with `sendRequest(String method, JSONObject params, Consumer<JSONObject> onOk, Consumer<JSONObject> onErr)`, `sendNotification(String, JSONObject)`, `setNotificationHandler(Consumer<JSONObject>)`, `close()`; `AcpClient(transport, BackendListener)` with `initialize()`, `newSession(String cwd)`, `loadSession(String sessionId, String cwd)`, `prompt(String sessionId, String text)`, `cancelSession(String sessionId)`, `answerPermission(String requestId, String optionId)`; `SessionRegistry` with `List<SessionInfo> list()`, `put(SessionInfo)`, `activeId()/setActive(String)`, `save()/load()` via injected `StringStore` (`get/put`); `SessionInfo { String sessionId; String cwd; String title; }`; `BackendListener { void onStatus(String); void onUpdate(JSONObject); void onPermissionRequest(String requestId, String sessionId, JSONArray options, JSONObject raw); }`. `PROTOCOL_VERSION` constant = value recorded in `fixtures/initialize.json`.

- [ ] **Step 1: Failing tests**

Transport: piped streams fed fixture lines → request/response correlation by id, unknown notification ignored (reader survives garbage line + banner line), notification handler receives `session/update` verbatim. Client: permission registry — inbound `session/request_permission` registers pending, emits to listener with agent options, `answerPermission` replies exactly once with fixture-shaped result (second answer is a no-op), process-death fails all pending with error callback. Registry: put/list/active round-trip through in-memory `StringStore`; corrupted stored JSON loads as empty, never throws.

- [ ] **Step 2: Run → FAIL.** **Step 3: Implement** reader thread (line-buffered, org.json), synchronized id counter + pending map, stderr untouched (handled by ManagedProcess listener). Permission result shape copied from fixture, not invented. **Step 4: Pass.** **Step 5: Commit** `feat: ACP client core with permission registry and session store`

### Task 7: Service ownership — TermuxService restructure, installer second stage

**Files:**
- Modify: `app/app/src/main/java/com/termux/app/TermuxService.java`
- Modify: `shared/.../TermuxInstaller.java` (second-stage execution)
- Create: `app/app/src/main/java/com/termux/app/backend/SamuraBackend.java` (composition root used by service + installer)
- Test: `app/app/src/test/java/com/termux/app/backend/SamuraBackendTest.java` (composition/lifecycle logic with fakes); on-device verification deferred to Task 9.

**Interfaces:**
- Consumes: Tasks 4–6 exactly as specified there.
- Produces service binder API for Task 8: `List<SessionInfo> getSessions()`, `String getActiveSessionId()`, `void newSession(String cwd)`, `void loadSession(String sessionId)`, `void sendPrompt(String sessionId, String text)`, `void cancelPrompt(String sessionId)`, `void answerPermission(String requestId, String optionId)`, `void setBackendListener(BackendListener)`; `SamuraBackend.start()`: sweep → proxy.ensureRunning → spawn acp (argv: `<libexec>/opencode-v2-musl.bin acp` executed directly — patched `PT_INTERP` loads musl; env `openCodeEnv`) → initialize → load active session or new in `$HOME`; `SamuraBackend.stop()`: fail pending, cancel, destroy acp, stop proxy monitor.

- [ ] **Step 1: Failing test** — fake factory composition: start order asserted (sweep before proxy before acp before initialize), stop destroys in reverse, acp exit triggers exactly one restart+reload, unauthenticated prompt error forwarded to listener without killing backend.

- [ ] **Step 2: Run → FAIL.** **Step 3: Implement** — `TermuxService` becomes a thin foreground-service shell delegating to `SamuraBackend` (keep service class/notification/wakelock behavior, drop session-list/terminal code paths left stubbed in Task 3). Installer: locate the second-stage invocation, replace terminal-session execution with `ManagedProcess` + `bionicEnv`, output to logcat; keep `SYMLINKS.txt` handling and add overlay refresh (if zip version stamp > installed stamp, re-extract `libexec/opencode` only). **Step 4: Pass + `assembleDebug`.** **Step 5: Commit** `feat: service owns proxy+acp lifecycle, installer second stage as subprocess`

### Task 8: Debug driver UI

**Files:**
- Replace: `app/app/src/main/java/com/termux/app/TermuxActivity.java` (terminal hosting removed in Task 3) with single-activity plain-Views driver (no Compose dependency)
- Modify: `AndroidManifest.xml` (launcher = driver; service exported=false)
- Test: manual runbook (Task 9 executes it); compile + lint green is this task's automated gate.

**Interfaces:**
- Consumes: Task 7 binder API + `BackendListener` exactly.
- Produces: status line (bootstrap/proxy/acp), session list + New (`$HOME`)/Load, prompt field + Send/Cancel, scrolling raw update log, permission dialog rendering agent-supplied `options` (optionId + label), service notification tapping back to activity while a permission is pending.

- [ ] **Step 1: Failing check** — `./gradlew assembleDebug` fails/errors on missing activity (record).
- [ ] **Step 2: Implement driver** using only framework Views; all backend calls via binder; listener callbacks marshalled to main thread; permission dialog blocks nothing in backend (registry in Task 6 owns queueing).
- [ ] **Step 3: Verify** `assembleDebug lint` succeeds; install on device, driver binds service, status reaches "acp connected".
- [ ] **Step 4: Commit** `feat: debug driver UI for ACP backend`

### Task 9: On-device verification (§9 of spec) + fixes

**Files:**
- Create: `docs/verification-2026-12-13.md` (in this repo) — checklist results.

**Interfaces:**
- Consumes: Tasks 2–8 artifacts. Produces: signed-off verification report; any fix commits referenced from it.

- [ ] **Step 1: Run the §9 checklist on the reference device** — fresh `dev.samura` install; bootstrap/second-stage clean (logcat), zero `com.termux/files` strings in installed prefix; `bash/git/rg/python3 --version` via a debug "run" action or adb shell in-prefix; proxy on 18080 restarts when killed; initialize + session/new + streaming prompt; permission approve *and* deny exercised; unauthenticated prompt error surfaces (clear test auth); Review-Focus runs: kill app `kill -9` mid-prompt → relaunch sweep+reload, stock Termux proxy simultaneously on 8080 untouched, garbage-line resilience already unit-tested.
- [ ] **Step 2: Fix loop** — defects found go back to owning task's commit style (small fix commit per defect, re-run affected checklist item).
- [ ] **Step 3: Record report + final gates** — `assembleDebug`, unit tests all green, `ps`/proc check shows no surviving samura children after service stop and no PTY-attached backend processes (`ps` TTY column).
- [ ] **Step 4: Commit** `docs: §9 verification report` (+ fix commits).
