# Choose project directory for new sessions (#31)

Date: 2026-12-16 · Status: approved direction (picker in sessions sheet; validated Home fallback with status)
Ticket: #45 in the parent tracker numbering = #31 "Choose project directory for new sessions" (blocks #32/#33)
Scope: pick an existing sandbox directory as the cwd for *new* sessions. No
creation (#32), no grouping (#33), no rename/delete (#34), no external folders.

## Why

Every session today runs in app-home (`files/home`): both UI creation sites
hardcode `TERMUX_HOME_DIR_PATH` (`HomeActivity.java:970,3822`) and both
cold-start fallbacks in `SamuraBackend.loadOrNew` use `homeDir`
(`SamuraBackend.java:1121,1125`). Users who keep checkouts under
`files/home/projects/` have to `cd` in every session. The ticket: choose an
existing project directory once, persist it, and have new sessions start
there — header shows its short name, existing sessions untouched.

User calls (2026-12-16): **picker lives in the sessions sheet** (approach A
below); **missing/unreadable active project falls back to Home with a
readable status**, never wedging creation; sandbox scope confirmed
(immediate subdirectories of `files/home/projects/` only).

## What it looks like

Sessions sheet (existing), with one new section above the New-session button:

```
┌────────────────────────────────────────┐
│ Sessions                               │
│ ● New session - 2026-12-16…            │
│   /data/…/files/home/projects/api      │  ← existing cwd subline, unchanged
│ …                                      │
│ Project for new sessions               │
│ ● Home                                 │  ← leaf dot = active project
│   samura                               │
│   api-server                           │
│ [ + New session ]                      │
└────────────────────────────────────────┘
```

Project rows mirror session rows (dot, 15sp name, mute full-path subline,
≥58dp). Tapping a row persists it as the active project, moves the dot,
toasts `Project: <short name>`, and leaves the sheet open — creation still
happens via the existing New-session button (which now uses the active
project). Header when a non-Home project is active:
`<session title> · <project short name>` (e.g. `New session · api-server`);
Home active shows the title alone (Home is the unmarked default).

If the remembered project became unavailable at startup, the sheet shows a
mute one-line note under the section label — `Previous project unavailable —
using Home` — until the user selects a project. This is the "readable
status" (builder-check ruling, seam 1): the header subline stays state-only
(Working/Idle/Stopped, per #error-display) and the notice is *pulled* by the
UI rather than pushed as a status (a pushed status is overwritten by
`acp ready` and cleared on session adoption).

## Approaches considered

1. **Picker section inside the sessions sheet (chosen, A).** The sheet is
   where sessions are created, so project choice sits one glance above the
   create button; reuses sheet styling, bounded viewport (#38), and row
   anatomy. Backend owns persistence + validation; UI creation sites stop
   hardcoding cwd.
2. **Dedicated header chip (B).** Most discoverable, but permanent header
   real estate for a rare action, a second sheet to maintain, and the
   header is already the tightest surface. Rejected.
3. **Sheet-as-grouping preview (C).** Fuses #31 with #33's grouping.
   Rejected: bundles two tickets' risk; #33 builds on this cleanly later.

## How it works

### Pure logic — new `backend/Projects.java` (builder-check ruling)

Testable without views (same pattern as `ConfigChips`), but placed in
`backend/` — `SamuraBackend:33-35` deliberately avoids depending on the
`home` package, and this helper is consumed by the backend, not the
view. `HomeActivity` imports it from `backend/` (one-way, same
direction as `ConfigOptionInfo` today).

- `Entry { String path; String name; boolean home; }`
- `list(File homeDir, File projectsRoot)` — Home entry first (path =
  homeDir absolute, name `"Home"`), then immediate subdirectories of
  projectsRoot that are **usable** (`isDirectory() && canRead() && canExecute()`),
  excluding hidden names (leading `.`), sorted by name
  case-insensitively (then case-sensitively to break ties).
  Missing/non-directory root → just Home. Unreadable root → just Home.
  Never throws. Filtering to usable entries at list time means every
  listed row is selectable (builder-check ruling — no
  listed-but-rejectable rows). (Symlinked dirs count as dirs — v1
  sandbox is by convention, not a security boundary.)
- `shortName(String path, String homePath)` — `"Home"` when path equals
  homePath, else the final path segment (trailing slashes trimmed);
  null/empty → `"Home"`.
- `isUsable(File dir)` — non-null, `isDirectory()`, `canRead()`,
  `canExecute()` (execute is required to run tools inside the cwd).
- `isSelectable(String path, File homeDir, File projectsRoot)` —
  `true` iff `path` is Home (`homeDir` absolute) **or** a direct,
  usable, non-hidden child of `projectsRoot` (builder-check seam 3).
  This is the sandbox invariant: the set of selectable paths is exactly
  the set of listed rows, so a stored/selected value can never name a
  directory the picker does not show.
- `resolve(String storedPath, File homeDir, File projectsRoot)` —
  returns a small result (`path` + `fellBack` flag): stored path when
  `isSelectable`; homeDir path otherwise, with `fellBack=true` only
  when a non-empty stored path was unselectable (so first-run default
  Home is silent).

### Persistence — `SessionRegistry`

- `KEY_ACTIVE_PROJECT = "sessions.activeProject.v1"` (absolute path).
- `getActiveProjectPath()` / `setActiveProjectPath(String)` (null/empty
  clears → Home), loaded in `load()`, written in `save()`, cleared on
  corrupt load — exactly like `rememberedModel` (#36) beside it.

### Backend — `SamuraBackend` (owns validation; single resolver)

Validation/clearing happens **at startup and on every resolve**, not only at
first creation (builder-check seam 2), so the header/picker never name a
ghost. A single `resolveActiveProjectLocked()`:

- reads the stored path; if non-empty and `Projects.isSelectable` →
  return it;
- if non-empty but unselectable → **clear it now**
  (`setActiveProjectPath(null)` + `save()`, so the status does not repeat
  on every respawn), stash a one-shot notice
  `"Previous project unavailable — using Home"` in a volatile field
  (`pendingProjectNotice`), and return `homeDir`;
- if empty → `homeDir`, silent.

Call `resolveActiveProjectLocked()` from:
- the initialize-ok consumer **before** `loadOrNew` (`SamuraBackend.java:936`),
  so cold-start creation and startup clearing both happen once per spawn;
- `String activeProjectCwd()` (used by UI creation);
- `List<Projects.Entry> listProjects()` (so the picker reflects reality);
- `setActiveProject(String)`.

Public surface:

- `String activeProjectCwd()` — `resolveActiveProjectLocked().path`.
- `String takeActiveProjectNotice()` — returns and clears
  `pendingProjectNotice` (one-shot pull, builder-check seam 1). This
  replaces the earlier `listener.onStatus(...)` emission, which loses the
  race against `onStatus("acp ready")` (`SamuraBackend.java:939`) and the
  session-adoption status clear (`HomeActivity.java:3949`) and can fire
  before a driver is registered (`TermuxService.java:133-134`).
- `boolean setActiveProject(String path)` — `null`/empty or Home →
  clear stored (Home default), `save()`, return `true`. A
  `Projects.isSelectable` path → store, `save()`, return `true`. An
  unselectable path → **leave the previous selection untouched**, return
  `false` (builder-check seam 4: a row that vanished between open and tap
  must not wipe a valid selection nor claim success).
- `loadOrNew` fallbacks (both `createNewSession(h, homeDir.getPath())`
  sites, ~1121/1125) → `createNewSession(h, activeProjectCwd())`.
  Loading an *existing* session keeps its recorded cwd — untouched.
- `newSession(String cwd)` stays a **trusted explicit cwd** (builder-check
  seam 5): the funnel does not re-whitelist, preserving the existing
  `/tmp/...` explicit-cwd tests (`SamuraBackendTest.java:1599` etc.). The
  UI always passes `getSamuraActiveProjectCwd()`, resolved synchronously
  before the call; a directory that vanishes in that tiny window surfaces
  through the normal `session/new` failure status, not a wedge.

All registry reads/writes stay under the registry's own synchronization; the
notice is a plain volatile field read by the UI thread, never held under a
backend lock.

### Service passthroughs — `TermuxService`

Mirror the existing `samura*`/`getSamura*` shape:
`getSamuraProjects()`, `getSamuraActiveProjectPath()`,
`samuraSetActiveProject(String) → boolean`, `getSamuraActiveProjectCwd()`,
`takeSamuraProjectNotice()` (null-backend → empty list / null / false /
home constant — never throws).

### UI — `HomeActivity`

- Track `mActiveProjectPath` + `mActiveProjectNotice` via
  `refreshActiveProjectFromService()`: reads
  `getSamuraActiveProjectPath()` and `takeSamuraProjectNotice()` (one-shot;
  when non-null, store it and show a toast once). Call it at the same
  points the backend can have resolved: `tryRegisterListener()`
  (`HomeActivity.java:932`, covers bind/resume and a service-respawn
  fallback resolved while backgrounded), immediately after each
  `samuraNewSession(...)` call (creation resolves synchronously), and
  after picker selection. Do **not** call it from `updateHeaderTitle()`
  (too hot; would toast at background refreshes).
- Header text: `nameForSession(...)` plus
  `" · " + Projects.shortName(...)` **only when** the stored path is
  non-Home; unchanged otherwise. `refreshActiveProjectFromService()`
  updates the header after the pull.
- Both creation sites (~970 cold-start-init, ~3822 sheet):
  `mService.samuraNewSession(mService.getSamuraActiveProjectCwd())`
  instead of the hardcoded home constant.
- Sessions sheet: new section container between the session rows and
  the New-session button — mute section label `Project for new sessions`
  (existing heading style, smaller), an optional mute notice line from
  `mActiveProjectNotice`, then one row per `getSamuraProjects()` entry:
  leaf dot when its path equals the stored active path, name, mute
  full-path subline. Rows rebuilt on sheet open and after a selection
  (`fillProjectRows`, mirroring `fillSessionsRows`). Selection calls
  `samuraSetActiveProject(path)`: on `true`, clear
  `mActiveProjectNotice`, refresh header + rows, toast `Project: <short
  name>`; on `false`, keep the current selection, toast `Project
  unavailable`, rebuild rows (the vanished row drops out), and leave the
  sheet open. Bounded-viewport measurement (#38) measures the final
  content, so the section is accounted for automatically — the section is
  filled before `content.measure(...)` (`HomeActivity.java:3549`), same
  as the session rows today.
- No other sheet behavior changes: session rows, delete, switch,
  refresh-on-open all untouched. Existing sessions keep their recorded
  cwd sublines (already true via `mergedSessionRows`).

## Non-goals

- Creating directories (#32), grouping sessions by project (#33),
  rename/delete via swipe (#34) — later tickets build on this.
- External/SAF folders, nested/recursive project discovery, symlinks
  policy beyond "usable = isDirectory/canRead/canExecute, which follow
  links"; a symlink to a usable dir counts (v1 sandbox is by convention,
  not a security boundary).
- Changing an existing session's cwd, or the running session when the
  active project changes (applies to *new* sessions only — say so in
  the toast-adjacent copy? No: selection toast stays `Project: <name>`;
  the section header "for new sessions" carries the meaning).

## Tests (CI-only, existing patterns)

- `ProjectsTest`: list ordering (Home first, case-insensitive sort,
  hidden skipped, files skipped, unreadable skipped, missing root → Home
  only); shortName (home, nested, trailing slash, null); isUsable
  (dir/file/missing); isSelectable (Home, direct child, nested child,
  outside-root, hidden); resolve (usable stored, unselectable stored →
  fellBack, empty stored → home silent).
- `SessionRegistryTest`: active-project round-trip, clear-on-null,
  corrupt → cleared.
- `SamuraBackendTest` (fake agent): sheet-path creation forwards the
  active project as `session/new` cwd; cold-start `loadOrNew` fallback
  creation uses the active project; missing project at startup → creates
  in Home, `takeActiveProjectNotice()` returns the message exactly once
  then null, stored value cleared; `setActiveProject` rejects a
  non-selectable path (returns false, previous selection kept) and
  accepts Home/child; existing-session load still uses its recorded cwd;
  explicit `newSession("/tmp/...")` still forwards verbatim.
- No device claim without an APK round (AC device check deferred).

## Files touched

- Create: `app/.../backend/Projects.java` (+ `ProjectsTest.java` under
  `app/src/test/.../backend/`)
- Modify: `app/.../backend/SessionRegistry.java`
- Modify: `app/.../backend/SamuraBackend.java`
- Modify: `app/.../TermuxService.java`
- Modify: `app/.../HomeActivity.java`
- Extend: `SessionRegistryTest.java`, `SamuraBackendTest.java`

## Commit + branch hygiene

App repo: fresh branch from current master (`feature/projects`),
commits tagged `(#31)`; no local builds. Parent repo: this spec only.
