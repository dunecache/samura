# Samura Android Backend Restructure — Design

**Date:** 2026-12-13
**Status:** Draft, awaiting approval
**Size:** Project (full design doc)

## Intent and why

Samura is a fork of Termux (app + packages) that embeds OpenCode as its only
purpose. Today, on a stock Termux install, OpenCode works only through a
hand-built layer outside the app: a shell wrapper script
(`$PREFIX/bin/opencode`) that rebuilds the environment in sh, launches a
Python proxy (`proxy.py` on 127.0.0.1:8080) plus a shell watchdog via
`nohup`, and execs a musl-linked OpenCode binary. The Termux backend
(`TermuxService`, terminal sessions) knows nothing about any of this; proxy,
watchdog, and OpenCode processes end up orphaned (reparented to init) when
the app process dies.

The restructure moves ownership of that layer into the Termux backend:
the app spawns and supervises exactly one OpenCode process, driven over the
Agent Client Protocol (ACP) on stdio pipes, with no PTY and no terminal
emulation anywhere. This is a *restructure of the launch flow*, not a
rewrite: OpenCode itself, `proxy.py`, the musl runtime stack, and the
Termux bootstrap machinery are all reused unchanged.

## Goals

- Forked Termux app with its own identity: applicationId `dev.samura`,
  prefix `/data/data/dev.samura/files/usr`, arm64 only, `targetSdkVersion`
  28 (required so the app may exec binaries from its app-private prefix on
  modern Android; sideload distribution only).
- Custom stripped bootstrap built from the forked termux-packages with
  `TERMUX_APP_PACKAGE=dev.samura`, containing the 21 seed packages listed
  below plus the OpenCode musl overlay.
- Backend owns all child processes: bootstrap second stage, `proxy.py`,
  and exactly one `opencode acp` process. No orphans, no `nohup`.
- OpenCode driven via ACP over stdio: `initialize`, `session/new`,
  `session/load`, `session/prompt`, `session/cancel`, streaming
  `session/update` notifications, and reverse `session/request_permission`
  requests answered by whoever is driving the app.
- PTY removed entirely: `:terminal-emulator` and `:terminal-view`
  modules deleted, no terminal hosting, extra keys, or terminal settings.
- A minimal debug driver UI (raw ACP log, session list, prompt box,
  permission buttons) exists only to verify the backend end-to-end. The
  product UI is a later, separate project.

## Non-goals

- Product/native chat UI (separate follow-up project; this design only
  defines the backend surface it will consume).
- Rewriting OpenCode, `proxy.py`, the musl stack, or the ACP protocol.
- Terminal emulation of any kind, including a hidden debug terminal.
- Google Play distribution (targetSdk 28 precludes it).
- x86_64 / emulator support (arm64 only).
- Publishing or enabling an apt repository (apt ships in the bootstrap
  with no sources enabled; a repo strategy is a later decision).
- Runtime package installation UX (no `pkg` frontend; `termux-tools` is
  not included).
- OpenCode binary self-update mechanism beyond app updates (see Overlay).

## Anti-goals

- Breaking coexistence with stock Termux (separate applicationId and
  signing key; never install into `com.termux`'s data directory).
- Orphaned child processes surviving service/app death.
- Polluting bionic children with musl settings (musl-only env vars are
  scoped per-child, never global).
- Shipping a bootstrap that references the old `com.termux` prefix
  anywhere (no byte-patching of stock bootstrap zips; packages are
  rebuilt for the new prefix).

## Constraints

- Android 15 device class: exec from app-private `files/usr` works only
  because targetSdk is 28 (W^X restriction applies at targetSdk ≥ 29).
  Verified on the reference device: Termux 0.118.3, targetSdk 28,
  Android 15.
- OpenCode binary is a musl-linked ET_EXEC ELF for aarch64
  (231 MB unpacked, ~113 MB gzipped). It cannot be loaded by Android's
  bionic linker; it runs via its bundled musl loader as `PT_INTERP`.
  **Spike ruling (Task 1):** the binary must be exec'd *directly*, not
  via explicit loader invocation — `acp` spawns a standalone server by
  re-execing `/proc/self/exe`, which under explicit-loader invocation
  is the loader itself and dies ("Standalone server exited before
  reporting readiness"). The overlay copy therefore has its
  `PT_INTERP` string patched `com.termux` → `dev.samura` (equal
  length, in-place byte replacement) and the loader is also installed
  at `$PREFIX/lib/ld-musl-aarch64.so.1`.
- Musl DNS does not work on Android (bionic resolver / blocked raw UDP
  port 53; Bun/c-ares bypasses resolv.conf fixes). Outbound HTTPS from
  OpenCode must continue to go through `proxy.py` on 127.0.0.1:8080,
  launched and supervised by the backend. `proxy.py` itself is unchanged.
- DNS for bionic children (apt, git, python) works through Android's
  resolver and does not need the proxy env.
- Bootstrap is built from source in the forked termux-packages via
  `scripts/build-bootstraps.sh` (`TERMUX_APP_PACKAGE` is read from
  `scripts/properties.sh`); only the aarch64 archive is built and shipped
  as `lib/arm64-v8a/libtermux-bootstrap.so` in the APK.
- Total APK will be roughly 140–160 MB, dominated by the OpenCode binary
  inside the bootstrap zip (DEFLATE-compressed; `gzip -9` of the binary
  alone is 113 MB).
- **Reference artifacts are pinned from the working reference device**
  (the device this design was developed on, where today's setup runs):
  wrapper at `$PREFIX/bin/opencode`, `proxy.py` and `proxy-watchdog.sh`
  at `$PREFIX/libexec/opencode/`, binary
  `opencode-v2-musl.bin` **v2.2.2** (SHA256
  `252250bb9fbbf15844855a1a940b1ff424b925e2b07b63f6855ecbf809ed5ddb`
  for `cli-linux-arm64-musl-2.2.2.tgz`), and the musl stack in
  `$PREFIX/lib/` (`ld-musl-aarch64.so.1`, `libstdc++.so.6.0.34`,
  `libgcc_s.so.1`). `libresolvefix.so` exists on device as a prebuilt
  only (no source found there; symbols show a single `libresolvefix.c`
  translation unit defining `open/openat/fopen/getaddrinfo/
  freeaddrinfo/gai_strerror`). First implementation milestone is a
  capture step: copy these artifacts out of the reference install and
  record a **golden environment** (the wrapper's complete export list)
  to diff the new backend's per-child env against. The builder has
  access to the reference device through Termux itself; installing
  `dev.samura` alongside stock Termux does not disturb the reference
  setup. Processes owned by the samura app run under a different uid,
  so external `ps`/kill verification of samura children is done from
  inside the service's own logs/proc scan (or adb if available), not
  from the Termux shell.

## Approaches considered

1. **ACP over stdio, service-managed subprocess (chosen).** The service
   spawns one `opencode acp` process with pipes. No port, password,
   health-check, or reconnect state machine for the local leg. Matches
   the embedding goal: exactly one backend-owned process, sessions are
   logical OpenCode conversations inside it.
2. **`opencode serve` subprocess + HTTP/SSE client (rejected).** Works
   and is curl-debuggable, but adds a localhost port, server password,
   health/retry logic, and an HTTP event-correlation problem for
   permission prompts. More machinery for no benefit at this scale.
3. **Keep the wrapper script as permanent launcher (rejected as the end
   state; acceptable as a first milestone).** Service spawns
   `bash wrapper acp`; wrapper keeps owning env/proxy. Fastest demo, but
   preserves the nohup/orphan watchdog pattern the restructure exists
   to remove.

PTY-based designs (hosting the OpenCode TUI in a terminal session) were
ruled out by decision before approaches: the terminal is dropped
entirely.

## The design

### 1. Fork identity and bootstrap (termux-packages)

- `scripts/properties.sh`: `TERMUX_APP_PACKAGE=dev.samura`
  (prefix becomes `/data/data/dev.samura/files/usr`).
- `scripts/build-bootstraps.sh`: `--architectures aarch64`, no
  `--android10` (that flag is for targetSdk ≥ 29 packaging). The
  `PACKAGES+=` list in `main()` is replaced with exactly these 21 seeds:

  `bash, dash, coreutils, diffutils, findutils, grep, sed, tar, gzip,
  procps, libbz2, termux-core, termux-exec, ca-certificates, git,
  ripgrep, patch, unzip, python, util-linux, apt`

  Rationale highlights: `bash` (login/profile, second-stage shebang),
  `dash` (`/bin/sh` for postinst/helper scripts), `coreutils`
  (ls/cp/mktemp/nohup/date…), `termux-core` + `termux-exec` (runtime
  foundation and shebang-rewrite preload), `ca-certificates`
  (`etc/tls/cert.pem`), `git`/`ripgrep` (OpenCode's external tools),
  `python` (runs `proxy.py`), `util-linux` (`flock` et al.),
  `apt` (kept for future on-demand installs; pulls `dpkg`, `gpgv`,
  `libgcrypt`, `libgnutls`, etc. as closure — also keeps the stock
  second-stage script's `dpkg --version` call working unchanged).
- One patch: remove `termux-tools` from `TERMUX_PKG_DEPENDS` in
  `packages/bash/build.sh`. Otherwise the builder drags in
  termux-tools' closure (curl, dialog, gawk, psmisc, termux-am…) that
  this design deliberately excludes. `bash` itself ships `etc/profile`,
  so login/profile behavior is preserved.
- Dependencies of the 21 seeds are built automatically; they are not
  listed by hand. Expected closure includes `openssl`, `zlib`, `pcre2`,
  `readline`, `ncurses`, `libiconv`, `libgmp`, `libc++`,
  `libandroid-selinux`, `libandroid-glob`, `libexpat`, `libcurl` +
  `libnghttp2/3`, `libngtcp2`, `libssh2`, `less` (via git), python's
  closure (`gdbm`, `libffi`, `liblzma`, `libsqlite`, `zstd`,
  `libandroid-posix-semaphore`, …), util-linux's (`libcap-ng`,
  `libsmartcols`, …), and apt's (`dpkg`, `gpgv`, `libgcrypt`,
  `libgnutls`, `liblz4`, `xxhash`, `termux-licenses`,
  `termux-keyring`, …).
- apt ships with **no enabled sources** (`sources.list.d` empty or
  commented). Enabling a repository is a later project decision.
- **Bootstrap builds are published as GitHub releases of
  `dunecache/samura-packages`** (the forked termux-packages repo).
  The build runs on Linux CI (upstream's Docker-based build), not on
  the device. The termux-app fork's packaging step consumes the
  released aarch64 bootstrap zip and places it as
  `lib/arm64-v8a/libtermux-bootstrap.so` in the APK. Exact workflow/
  caching layout is a builder detail. (APK signing-key custody is the
  one remaining open owner item — see Risks.)

### 2. OpenCode overlay (not termux-packages)

Added to the bootstrap rootfs at build time, after debs are extracted
(a custom step in the fork's bootstrap build), under
`$PREFIX/libexec/opencode/`:

```
libexec/opencode/
  opencode-v2-musl.bin          # 231 MB, mode 0700; PT_INTERP patched
                                # com.termux -> dev.samura (equal length)
  proxy.py                      # unchanged
  proxy-watchdog.sh             # retired (see §4), kept out of the zip
  lib/
    ld-musl-aarch64.so.1        # musl loader (also SONAME libc.musl-aarch64.so.1)
    libstdc++.so.6              # musl build (symlink to .so.6.0.34 as needed)
    libgcc_s.so.1               # musl build — kept out of $PREFIX/lib so
                                # bionic children can never resolve it
    libresolvefix.so            # resolv.conf / getaddrinfo interposer
```

Musl libraries live in their own subdirectory, not `$PREFIX/lib`, so a
bionic child can never accidentally load the musl `libgcc_s.so.1`. The
overlay lands via the existing `TermuxInstaller` first-stage extraction;
on app upgrade the installer must refresh overlay files when the bundled
bootstrap version changes (version stamp file in the zip; exact mechanism
is a builder detail).

### 3. App structure (termux-app fork)

- `applicationId=dev.samura`, `targetSdkVersion=28`, own signing key,
  arm64 only. Only the aarch64 `libtermux-bootstrap.so` is packaged
  (the other three ABI bootstraps, ~79 MB, are deleted).
- Deleted: `:terminal-emulator` and `:terminal-view` Gradle modules and
  every reference to them; `SettingsActivity`, `HelpActivity`,
  `ReportActivity`, `TermuxFileReceiverActivity`, `RunCommandService`,
  plugin/shortcut receivers, extra-keys UI — and their manifest entries.
- Kept, lightly restructured: `TermuxInstaller` (first stage +
  `SYMLINKS.txt` handling), the bootstrap second-stage runner,
  `TermuxConstants`-style path/env derivation (now from the new package
  name), and `TermuxService` as the foreground-service owner of child
  processes (class name may change; role does not).
- The second-stage script (bash, runs dpkg postinsts) is executed as a
  plain pipe subprocess with output to logcat — it no longer needs a
  terminal session to run.

### 4. Backend process ownership

A single foreground service owns every child. The execution primitive
is a plain `ProcessBuilder` spawn (env map, working directory, piped
stdin/stdout/stderr) with reader threads; there is no PTY anywhere.

- **ProxyManager**: spawns `python3 $PREFIX/libexec/opencode/proxy.py`
  with `PROXY_DEBUG=1` and `PROXY_PORT=18080` in its env. Health is a
  loopback socket connect to 127.0.0.1:**18080** (the same check
  today's wrapper/watchdog do, done in Kotlin). **Distinct-port
  decision (settled):** samura's proxy always uses 18080 so it can run
  simultaneously with stock Termux's proxy on 8080; the two are
  distinguished by cmdline path (`dev.samura` vs `com.termux` prefix),
  so the startup sweep and stale-kill can never touch stock Termux's
  instance. The overlay copy of `proxy.py` gets the one hardcoded
  `"127.0.0.1:8080"` self-check string adjusted to the chosen port;
  stock `proxy.py` itself is otherwise unchanged. On death it restarts the proxy after killing any stale
  instance by exact cmdline (the `pkill -fx` semantics, done via
  process enumeration or simply by tracking its own child handle).
  `proxy-watchdog.sh` is retired: its loop becomes this manager.
  Log rotation (1 MB truncate-in-place) is replicated or dropped —
  builder detail, proxy.log size must stay bounded.
- **AcpProcess**: spawns `$PREFIX/libexec/opencode/opencode-v2-musl.bin acp`
  directly (kernel invokes the loader via the patched `PT_INTERP`;
  loader file also present at `$PREFIX/lib/ld-musl-aarch64.so.1`)
  with the per-child env from §5. Owns the JSON-RPC plumbing (§6).
  On unexpected exit: restart with backoff, then reload sessions (§7).
- **Teardown**: service stop destroys all tracked children
  (`destroy()`, brief wait, `destroyForcibly()`), including anything
  OpenCode spawned that is still in its process group where the
  platform allows. Exit criterion includes a `ps` check: no
  `opencode`/`proxy.py` processes survive service stop.
- **SIGKILL reconciliation (settled)**: graceful teardown cannot run
  when Android kills the app process, and plain `ProcessBuilder`
  children survive that (today's orphan problem). Rather than a
  native `PR_SET_PDEATHSIG` launcher (deferred; racy and adds a native
  component), the service performs a **startup sweep** before every
  spawn: scan `/proc` for cmdlines matching samura's own
  `libexec/opencode` paths (acp binary, proxy.py), kill any stale
  instances, and only then check the proxy port / spawn fresh
  processes. This also covers the stale-acp-holding-OpenCode's-state-DB
  case. The sweep must match samura paths only — never stock Termux's
  identically-named processes (see open port question).

### 5. Environment construction (per child type)

One env builder in the backend replaces the wrapper script's sh logic.
Shared base (all children):

- `HOME=<files>/home`, `PREFIX=<files>/usr`,
  `PATH=<prefix>/bin:<system paths>`, `TMPDIR=$HOME/tmp` (created),
  `TEMP`/`TMP` mirroring `TMPDIR`, `TERM=xterm-256color`,
  `LANG=en_US.UTF-8` (or preserved),
  `TZ` from the Android system timezone,
  `SHELL=<prefix>/bin/bash` (OpenCode's shell tool executes `$SHELL`;
  the golden wrapper relies on the login shell to set this, the backend
  must set it explicitly), `ANDROID_ROOT=/system` (or preserved),
  `TERMUX_VERSION` from the app's own version (the wrapper passes the
  host env var through; golden-env diff in the spike confirms exact
  expected values, including whether any `XDG_*`/`OPENCODE_*` vars must
  be added — none are set by today's wrapper),
  `LD_LIBRARY_PATH=<prefix>/lib` (bionic libs),
  `SSL_CERT_FILE`/`NODE_EXTRA_CA_CERTS`/`CURL_CA_BUNDLE`
  `=<prefix>/etc/tls/cert.pem`.

OpenCode (acp) child surface additions, replacing today's wrapper
exports for that process only:

- `LD_PRELOAD=<prefix>/libexec/opencode/lib/libresolvefix.so`
- `LD_LIBRARY_PATH=<prefix>/libexec/opencode/lib:<prefix>/lib`
- `HTTP_PROXY`/`HTTPS_PROXY` (and lowercase) `=http://127.0.0.1:18080`
  (samura's proxy port, see §4), `NO_PROXY=localhost,127.0.0.1,::1`
- `NODE_OPTIONS=--dns-result-order=ipv4first`

Proxy child: base env + `PROXY_DEBUG=1`, *without* any proxy variables
and without the musl preload. Second-stage/apt/git children: base env
only. No child inherits another child's musl-specific variables.

### 6. ACP client core

New code in the backend (Kotlin or Java — builder's call, staying close
to the existing Java codebase minimizes integration friction). Pure
protocol logic, no View dependencies; it reports to callbacks/flows.

- Transport: NDJSON (one JSON-RPC 2.0 message per line) on the child
  process's stdin/stdout. A dedicated reader thread parses lines;
  stderr goes to logcat and a bounded log file.
- Outgoing requests (with id → pending-future map): `initialize`
  (protocol version and client capabilities settled against the actual
  binary during implementation spike; `terminal` and `fs` capabilities
  declared **false** — OpenCode runs tools internally), `session/new`
  (`cwd`, empty `mcpServers`), `session/load` (`sessionId`, `cwd`),
  `session/prompt` (text content block).
- `session/cancel` is a notification (no id).
- Incoming notifications are surfaced verbatim (as parsed JSON) to the
  driver/UI layer: `session/update` variants (`agent_message_chunk`,
  `agent_thought_chunk`, `tool_call`, `tool_call_update`, `plan`,
  `usage_update`, …) are passed through uninterpreted by the backend.
- Reverse requests from agent: `session/request_permission` must be
  answered with the client's chosen outcome; anything unanswered
  blocks the agent, so the callback contract must always resolve
  (settled policy): the ACP core keeps a **pending-request registry**
  keyed by JSON-RPC id; requests queue there indefinitely while the
  service lives (the agent simply blocks on that session), the service
  posts a notification so the user can return and answer, and the
  driver renders the **agent-supplied options** from the request
  (kinds such as allow-once / allow-always / reject) rather than
  hardcoding approve/deny. Auto-deny exists only behind an explicit
  debug toggle. Resolution removes the registry entry and replies
  exactly once.
- Unknown methods/notifications are logged and ignored, never fatal.

### 7. Session registry and lifecycle

Terminology fixed by this design: a **backend process** is the single
`opencode acp` child; an **OpenCode session** is a conversation inside
it. There is exactly one of the former and arbitrarily many of the
latter.

- Registry stores, per OpenCode session: `sessionId`, `cwd`, display
  title if known, created/last-used order. OpenCode itself persists
  conversation state under `$HOME/.local/share/opencode`; the registry
  only needs ids + cwd to rebuild the list (SharedPreferences or
  DataStore — builder detail).
- Cold start: ensure bootstrap → start proxy (wait for port) → spawn
  acp → `initialize` → if a previous active session id is stored,
  `session/load` it in its cwd; else `session/new` in the default cwd
  (`$HOME`).
- Switching project = `session/new`/`session/load` with that cwd.
  Tabs in a future UI map to OpenCode sessions, never to processes.
- AcpProcess death: restart with backoff, re-`initialize`, reload the
  active session. Proxy death is independent and handled by
  ProxyManager without touching the acp process.
- The app must not assume the agent is single-session-concurrent;
  prompts are issued for one session at a time by the driver layer
  (concurrent prompts are a UI-project concern).

### 8. Debug driver UI (throwaway, in-scope only as a harness)

One activity, programmatic or minimal Compose — builder's call, kept
deliberately ugly:

- Bootstrap progress / status line (extracting, second stage, proxy up,
  acp connected).
- Session list (from the registry), "New session" (cwd = `$HOME`),
  tap to load.
- Prompt input + Send + Cancel.
- Scrolling raw `session/update` log.
- Permission dialog showing the raw request JSON with Approve-once /
  Deny buttons.

Its only job is proving §9. The product UI replaces it wholesale in a
later project; nothing in the backend may depend on this driver.

## Verification criteria (exit conditions)

1. Fresh install of the fork under `dev.samura` on a stock device:
   bootstrap extracts, second stage completes successfully, no
   `com.termux` paths referenced by any installed file (grep test).
2. `bash`, `git`, `rg`, `python3` from the stripped bootstrap all run
   (`--version`), in the new prefix.
3. Proxy listening on 127.0.0.1:8080 before acp spawn; killing the
   proxy process results in automatic restart by the service.
4. ACP `initialize` handshake succeeds against the bundled binary
   (also with no credentials provisioned — unauthenticated start is a
   supported state, auth errors surface verbatim). With a test-only
   provider credential provisioned on the device (never shipped):
   `session/new` in a test git repo inside `$HOME`, one text prompt,
   streaming `agent_message_chunk` updates visible in the driver.
5. A prompt that triggers a shell tool and a permission request:
   request surfaces in the driver, both Approve and Deny are exercised,
   agent continues correctly after each.
6. Kill the app process mid-session (`kill -9` equivalent, not graceful
   stop); relaunch: startup sweep clears stale samura children, same
   session reloads with history intact, no duplicate zombie acp/proxy.
7. Stop the service: `ps` shows no surviving `opencode`, `proxy.py`,
   or watchdog processes.
8. No PTY: the APK contains no terminal-emulator/view code, and no
   process is spawned under a pseudo-terminal (spawn implementation
   review + `ps` TTY column empty for backend children).

## Risks and open builder decisions

- **ACP dialect of this exact binary** (protocol version value,
  `initialize` params it expects, `session/load` parameter names):
  settle with a short spike against the bundled binary before writing
  the client; capture request/response pairs as fixtures.
- **Stdio framing**: NDJSON assumed; confirm no banner/preamble lines
  are written to stdout by the acp server (stderr is for logs).
- **Java vs Kotlin** for new backend code, and threads vs coroutines:
  builder decides, favoring minimal friction with the existing
  Java/termux-shared code.
- **Process-group cleanup**: OpenCode's shell-tool grandchildren may
  outlive a hard kill; `destroyForcibly` on the direct child plus
  best-effort enumeration is accepted for v1.
- **Overlay refresh on app upgrade**: stamping mechanism (bootstrap
  version file vs. package version compare) left to builder; must not
  silently keep a stale 231 MB binary.
- **Proxy log rotation**: replicate watchdog's truncate-at-1 MB or
  drop; proxy.log must not grow unbounded.
- **apt sources file**: ship empty vs. commented template; either is
  acceptable, shipping *enabled* official sources is not.
- **Proxy port coexistence** (settled): samura uses distinct port
  18080 (via `PROXY_PORT`, one hardcoded self-check string adjusted
  in the overlay copy), so samura and stock Termux proxies — and the
  startup sweep — never collide.
- **`libresolvefix` provenance** (deferred by owner): the prebuilt
  `.so` was probably produced by the script that installs OpenCode
  for Termux; its source was not found on the reference device.
  V1 ships the captured prebuilt (same device/binary pairing, known
  working). Recovering or rebuilding the source (resolv.conf redirect
  in `open/openat/fopen`, getaddrinfo family via `dlopen`) is a named
  follow-up before relying on it long-term or redistributing beyond
  sideloads. This is a prebuilt-only artifact risk.
- **Provider credentials** (settled direction): the product UI (later
  project) will have UI for adding providers. This backend design
  therefore assumes a fresh HOME may have *no* credentials:
  `initialize`/`session/new` must succeed unauthenticated, and a
  prompt without credentials must surface the agent's auth error
  verbatim in the debug driver rather than crashing the backend.
  §9 verification prompts require the tester to provision one
 (provider credential on the test device only — e.g. copying the
  reference install's existing auth, or manual login); test
  credentials are never shipped in the APK and are not a product flow.
- **APK signing-key custody** (deferred by owner to later): bootstrap
  builds are settled (GitHub releases of `dunecache/samura-packages`).
  The `dev.samura` app-signing keystore is *not* decided yet and is
  not needed for development builds. It must be generated exactly
  once before the first distributed release build — that key then
  permanently governs upgrades (CI secret + offline backup when
  created; switching keys later forces uninstall/data loss). The
  bootstrap zip needs no separate signing (the APK signature covers
  it; release SHA256 checksums suffice).

## What this leaves to the builder

Implementation sequencing, exact class/file layout inside the forked
termux-app, ACP spike fixtures, JSON parsing library choice available
to the app module, and the debug driver's exact look. Everything in
§§1–8 that says "builder detail" is theirs to settle without coming
back, provided the verification criteria in §9 still pass.
