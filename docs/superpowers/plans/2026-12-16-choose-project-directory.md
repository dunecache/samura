# Choose Project Directory Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Pick an existing sandbox directory (`files/home` or a directory under `files/home/projects/`) as the cwd for new sessions, persisted across relaunch, surfaced in the header and sessions sheet, with a readable Home fallback when it vanishes.

**Architecture:** New pure `backend/Projects.java` owns listing/selectability/resolution. `SessionRegistry` persists the active project path. `SamuraBackend` validates at startup and on resolve, pulls a one-shot fallback notice, and routes cold-start creation through the active project. `TermuxService` passes through; `HomeActivity` renders the header suffix, creation cwd, pulled notice, and a picker section in the sessions sheet.

**Tech Stack:** Plain framework Views, Quiet Terminal tokens, Java 8 source level (no `var` / `String.repeat` / switch expressions), JUnit4 + Robolectric (existing backend test pattern), CI-only builds.

**Spec:** `docs/superpowers/specs/2026-12-16-choose-project-directory-design.md`

## Global Constraints

- Selectable set = Home (`files/home`) OR a direct, usable (`isDirectory && canRead && canExecute`), non-hidden child of `<home>/projects`. No recursion, no external/SAF folders, no directory creation.
- Existing sessions keep their recorded cwd; only *new* sessions use the active project.
- Header subline stays state-only (Working/Idle/Stopped). The unavailable-project notice is pulled via `takeActiveProjectNotice()`, never emitted as an `onStatus` string.
- `SamuraBackend.newSession(cwd)` remains a trusted explicit cwd (existing `/tmp/...` tests stay untouched); only `activeProjectCwd()` resolves/validates.
- Plain Views only, no new dependencies, ≥44dp touch targets (rows ≥58dp); project rows use leaf/line dots only (no raised background — that belongs to the active session row).
- No local builds/tests. App repo: fresh branch `feature/projects` from master, commits tagged `(#31)`. No device claims until an APK round.

## Review Focus

- A project directory deleted while the picker is open: tapping that row must NOT wipe the current valid selection or toast success — `setActiveProject` returns `false`, selection unchanged, `Project unavailable` toast, rows rebuilt.
- Home equality with trailing slashes / null: header must never show `Home · Home`; `isHome`/`shortName` normalize trailing slashes; selectable Home is accepted without an `isUsable` check.
- Cold-start auto-create when the remembered project vanished: session still created in Home, composer usable, notice survives until the UI pulls it (once), stored value cleared so it doesn't repeat.
- Loading an existing session whose recorded cwd no longer exists must still call `session/load` with that recorded cwd (unchanged), not substitute the active project.
- A symlink to a usable directory counts as usable/selectable (follows links); a directory that turns unreadable between list and tap fails readably (`false` + `Project unavailable`), never silently clears the previous choice.

## File Structure

- Create: `app/app/src/main/java/com/termux/app/backend/Projects.java` — pure list/shortName/isHome/isUsable/isSelectable/resolve.
- Create: `app/app/src/test/java/com/termux/app/backend/ProjectsTest.java` — filesystem + mapping tests.
- Modify: `app/app/src/main/java/com/termux/app/backend/SessionRegistry.java` — `KEY_ACTIVE_PROJECT`, field, load/save/clear-on-corrupt, getter/setter.
- Modify: `app/app/src/test/java/com/termux/app/backend/SessionRegistryTest.java` — persistence tests.
- Modify: `app/app/src/main/java/com/termux/app/backend/SamuraBackend.java` — resolver, startup validation, notice, `setActiveProject`, `getActiveProjectPath`, `listProjects`, `loadOrNew` cwd.
- Modify: `app/app/src/test/java/com/termux/app/backend/SamuraBackendTest.java` — FakeServer `newSessionParams` recording + cwd/notice/selection/load tests.
- Modify: `app/app/src/main/java/com/termux/app/TermuxService.java` — five passthroughs.
- Modify: `app/app/src/main/java/com/termux/app/HomeActivity.java` — header suffix, creation cwd, notice pull, picker section.

---

### Task 1: `Projects` pure helper

**Files:**
- Create: `app/app/src/main/java/com/termux/app/backend/Projects.java`
- Test: `app/app/src/test/java/com/termux/app/backend/ProjectsTest.java`

**Interfaces:**
- Consumes: nothing.
- Produces (package `com.termux.app.backend`):
  - `public static final class Entry { public final String path; public final String name; public final boolean home; public Entry(String path, String name, boolean home); }`
  - `public static final class Resolution { public final String path; public final boolean fellBack; public Resolution(String path, boolean fellBack); }`
  - `public static List<Entry> list(File homeDir, File projectsRoot)` — Home entry first (`path = homeDir.getAbsolutePath()`, `name = "Home"`, `home = true`), then immediate children of `projectsRoot` where `!name.startsWith(".") && isUsable(child)`, sorted by name `compareToIgnoreCase` then `compareTo`; null/non-directory/unreadable root → Home only; never throws.
  - `public static String shortName(String path, String homePath)` — `"Home"` when path null/empty or equals homePath after trimming trailing `/`; else last path segment (trailing slashes trimmed).
  - `public static boolean isHome(String path, File homeDir)` — true iff normalized `path` equals normalized `homeDir` absolute path; null-safe (null/empty/homeDir null → false). Trims trailing slashes.
  - `public static boolean isUsable(File dir)` — non-null, `isDirectory()`, `canRead()`, `canExecute()`.
  - `public static boolean isSelectable(String path, File homeDir, File projectsRoot)` — true iff `isHome(path, homeDir)` OR `path` is a direct non-hidden usable child of `projectsRoot` (normalized absolute-path comparison via `new File(path).getAbsolutePath()` against `child.getAbsolutePath()`).
  - `public static Resolution resolve(String storedPath, File homeDir, File projectsRoot)` — home path when `storedPath` is null/empty (fellBack=false); stored path when selectable (fellBack=false); else home path with fellBack=true.
  - Normalization helper: trim trailing `/` (not the single `/` root) so `/home/` and `/home` compare equal.

- [ ] **Step 1: Write the failing tests**

`ProjectsTest` (plain JUnit4, no Robolectric needed):

```java
package com.termux.app.backend;

import org.junit.Test;
import java.io.File;
import java.nio.file.Files;
import java.util.List;
import static org.junit.Assert.*;

public class ProjectsTest {
    private static File tmpRoot() {
        File root = new File("/tmp/sam-projects-test-" + System.nanoTime());
        assertTrue(root.mkdirs());
        return root;
    }
    private static void deleteTree(File f) {
        if (f == null) return;
        File[] kids = f.listFiles();
        if (kids != null) for (File k : kids) deleteTree(k);
        f.delete();
    }

    @Test public void listHomeFirstSkipsHiddenAndFilesAndSorts() throws Exception {
        File root = tmpRoot();
        try {
            File home = new File(root, "home"); assertTrue(home.mkdirs());
            File projects = new File(root, "projects"); assertTrue(projects.mkdirs());
            assertTrue(new File(projects, "zeta").mkdirs());
            assertTrue(new File(projects, "Alpha").mkdirs());
            assertTrue(new File(projects, "beta").mkdirs());
            assertTrue(new File(projects, ".git").mkdirs());
            assertTrue(new File(projects, "notes.txt").createNewFile());
            List<Projects.Entry> entries = Projects.list(home, projects);
            assertEquals(4, entries.size());
            assertEquals("Home", entries.get(0).name);
            assertEquals(home.getAbsolutePath(), entries.get(0).path);
            assertTrue(entries.get(0).home);
            assertEquals("Alpha", entries.get(1).name);
            assertEquals("beta", entries.get(2).name);
            assertEquals("zeta", entries.get(3).name);
            assertFalse(entries.get(1).home);
        } finally { deleteTree(root); }
    }

    @Test public void listMissingRootReturnsHomeOnly() {
        File root = tmpRoot();
        try {
            File home = new File(root, "home"); assertTrue(home.mkdirs());
            List<Projects.Entry> entries = Projects.list(home, new File(root, "nope"));
            assertEquals(1, entries.size());
            assertEquals("Home", entries.get(0).name);
        } finally { deleteTree(root); }
    }

    @Test public void shortNameAndIsHomeNormalizeTrailingSlash() {
        String home = "/data/data/dev.samura/files/home";
        File homeDir = new File(home);
        assertEquals("Home", Projects.shortName(home, home));
        assertEquals("Home", Projects.shortName(home + "/", home));
        assertEquals("Home", Projects.shortName(null, home));
        assertEquals("Home", Projects.shortName("", home));
        assertEquals("samura", Projects.shortName(home + "/projects/samura", home));
        assertEquals("samura", Projects.shortName(home + "/projects/samura/", home));
        assertTrue(Projects.isHome(home + "/", homeDir));
        assertTrue(Projects.isHome(home, homeDir));
        assertFalse(Projects.isHome(null, homeDir));
        assertFalse(Projects.isHome("/tmp/x", homeDir));
    }

    @Test public void isSelectableRulesAndSymlink() throws Exception {
        File root = tmpRoot();
        try {
            File home = new File(root, "home"); assertTrue(home.mkdirs());
            File projects = new File(root, "projects"); assertTrue(projects.mkdirs());
            File api = new File(projects, "api"); assertTrue(api.mkdirs());
            File nested = new File(api, "sub"); assertTrue(nested.mkdirs());
            File hidden = new File(projects, ".secret"); assertTrue(hidden.mkdirs());
            File outside = new File(root, "outside"); assertTrue(outside.mkdirs());
            File file = new File(projects, "file.txt"); assertTrue(file.createNewFile());
            File link = new File(projects, "linked");
            Files.createSymbolicLink(link.toPath(), api.toPath());

            assertTrue(Projects.isSelectable(home.getAbsolutePath(), home, projects));
            assertTrue(Projects.isSelectable(api.getAbsolutePath(), home, projects));
            assertTrue(Projects.isSelectable(link.getAbsolutePath(), home, projects));
            assertFalse(Projects.isSelectable(nested.getAbsolutePath(), home, projects));
            assertFalse(Projects.isSelectable(hidden.getAbsolutePath(), home, projects));
            assertFalse(Projects.isSelectable(outside.getAbsolutePath(), home, projects));
            assertFalse(Projects.isSelectable(file.getAbsolutePath(), home, projects));
            assertFalse(Projects.isSelectable(null, home, projects));
        } finally { deleteTree(root); }
    }

    @Test public void isUsableRejectsFileAndMissing() throws Exception {
        File root = tmpRoot();
        try {
            File dir = new File(root, "d"); assertTrue(dir.mkdirs());
            File f = new File(root, "f"); assertTrue(f.createNewFile());
            assertTrue(Projects.isUsable(dir));
            assertFalse(Projects.isUsable(f));
            assertFalse(Projects.isUsable(new File(root, "missing")));
            assertFalse(Projects.isUsable(null));
        } finally { deleteTree(root); }
    }

    @Test public void resolveCases() throws Exception {
        File root = tmpRoot();
        try {
            File home = new File(root, "home"); assertTrue(home.mkdirs());
            File projects = new File(root, "projects"); assertTrue(projects.mkdirs());
            File api = new File(projects, "api"); assertTrue(api.mkdirs());

            Projects.Resolution ok = Projects.resolve(api.getAbsolutePath(), home, projects);
            assertEquals(api.getAbsolutePath(), ok.path);
            assertFalse(ok.fellBack);

            Projects.Resolution missing = Projects.resolve(
                    new File(projects, "gone").getAbsolutePath(), home, projects);
            assertEquals(home.getAbsolutePath(), missing.path);
            assertTrue(missing.fellBack);

            Projects.Resolution empty = Projects.resolve(null, home, projects);
            assertEquals(home.getAbsolutePath(), empty.path);
            assertFalse(empty.fellBack);
            assertFalse(Projects.resolve("", home, projects).fellBack);
        } finally { deleteTree(root); }
    }
}
```

- [ ] **Step 2: Run test to verify it fails**

Controller runs CI for the branch (`gh run watch`) after push; expected compile failure: `Projects` does not exist. (No local Gradle.)

- [ ] **Step 3: Implement `Projects` in `app/.../backend/Projects.java`**

One class, static helpers, private `trimTrailingSlash(String)` (returns `"/"` for null/empty-root, else strips trailing `/`). `isHome` compares `trimTrailingSlash(new File(path).getAbsolutePath())` against `trimTrailingSlash(homeDir.getAbsolutePath())` (guard null path / null homeDir). `isSelectable` returns true when `isHome`, else require `projectsRoot != null`, `path != null`, not empty: `File candidate = new File(path); String candidateAbs = trimTrailingSlash(candidate.getAbsolutePath());` compare with each direct usable non-hidden child's absolute path (normalize both via trimTrailingSlash); require the candidate's parent equals `projectsRoot.getAbsolutePath()` and `isUsable(candidate)`. `resolve` per signature. Never throw (catch SecurityException / nulls).

- [ ] **Step 4: Run test to verify it passes**

Controller pushes branch and waits on CI: `ProjectsTest` passes and full unit suite green. Answer any compile/test output until green.

- [ ] **Step 5: Commit**

```bash
cd /data/data/com.termux/files/home/projects/samura/app
git add app/src/main/java/com/termux/app/backend/Projects.java app/src/test/java/com/termux/app/backend/ProjectsTest.java
git commit -m "feat: project listing and selectability helper (#31)"
```

---

### Task 2: `SessionRegistry` active-project persistence

**Files:**
- Modify: `app/app/src/main/java/com/termux/app/backend/SessionRegistry.java`
- Test: `app/app/src/test/java/com/termux/app/backend/SessionRegistryTest.java`

**Interfaces:**
- Consumes: nothing.
- Produces:
  - `KEY_ACTIVE_PROJECT = "sessions.activeProject.v1"` (private static final).
  - `public synchronized String getActiveProjectPath()` — `null` when unset.
  - `public synchronized void setActiveProjectPath(String path)` — null/empty clears to `null`.

- [ ] **Step 1: Write failing tests** in `SessionRegistryTest` (existing `MemStore` pattern; check the file's store helper and reuse it):

```java
@Test public void activeProjectPersistsRoundTrip() {
    MemStore store = new MemStore();
    SessionRegistry first = new SessionRegistry(store);
    first.setActiveProjectPath("/data/home/projects/api");
    first.save();
    SessionRegistry second = new SessionRegistry(store);
    second.load();
    assertEquals("/data/home/projects/api", second.getActiveProjectPath());
}

@Test public void activeProjectClearOnNullAndEmpty() {
    SessionRegistry registry = new SessionRegistry(new MemStore());
    registry.setActiveProjectPath("/tmp/p");
    registry.setActiveProjectPath(null);
    assertNull(registry.getActiveProjectPath());
    registry.setActiveProjectPath("/tmp/p");
    registry.setActiveProjectPath("");
    assertNull(registry.getActiveProjectPath());
}

@Test public void activeProjectClearedOnCorruptLoad() {
    MemStore store = new MemStore();
    SessionRegistry registry = new SessionRegistry(store);
    registry.setActiveProjectPath("/tmp/p");
    registry.save();
    store.map.put("sessions.v1", "{not-json");
    SessionRegistry reloaded = new SessionRegistry(store);
    reloaded.load();
    assertNull(reloaded.getActiveProjectPath());
}
```

- [ ] **Step 2: Run test to verify it fails** (CI compile: method missing).

- [ ] **Step 3: Implement in `SessionRegistry.java`**

Mirror `rememberedModelId`: add the field, reset it in `load()` and in the catch block, read `store.get(KEY_ACTIVE_PROJECT)` (non-empty → value else null), write `store.put(KEY_ACTIVE_PROJECT, activeProjectPath)` in `save()`, add getter/setter with null/empty → null.

- [ ] **Step 4: Run test to verify it passes** (CI green).

- [ ] **Step 5: Commit**

```bash
git add app/src/main/java/com/termux/app/backend/SessionRegistry.java app/src/test/java/com/termux/app/backend/SessionRegistryTest.java
git commit -m "feat: persist active project path in SessionRegistry (#31)"
```

---

### Task 3: `SamuraBackend` resolver, startup validation, notice, picker API

**Files:**
- Modify: `app/app/src/main/java/com/termux/app/backend/SamuraBackend.java`
- Test: `app/app/src/test/java/com/termux/app/backend/SamuraBackendTest.java`

**Interfaces:**
- Consumes: `Projects.*` (Task 1), `SessionRegistry.setActiveProjectPath/getActiveProjectPath` (Task 2).
- Produces:
  - `static final String PROJECT_UNAVAILABLE_NOTICE = "Previous project unavailable — using Home";` (package-private constant for tests).
  - `public String activeProjectCwd()` — resolves and returns cwd (home on fallback).
  - `public String takeActiveProjectNotice()` — returns pending notice once then null.
  - `public boolean setActiveProject(String path)` — true when applied (Home/direct usable child), false when unselectable (leaves previous selection untouched).
  - `public String getActiveProjectPath()` — resolves first, returns stored path (null for Home/default or after fallback clear).
  - `public List<Projects.Entry> listProjects()` — resolves first, returns live `Projects.list(homeDir, new File(homeDir, "projects"))`.
  - `private void resolveActiveProjectLocked()` + `private File projectsRoot()`.

- [ ] **Step 1: Add FakeServer recording + failing tests**

In `FakeServer` add:
```java
final List<JSONObject> newSessionParams = new CopyOnWriteArrayList<>();
```
and in the `"session/new"` branch right after `JSONObject newParams = msg.optJSONObject("params");`:
```java
if (newParams != null) {
    try { newSessionParams.add(new JSONObject(newParams.toString())); }
    catch (Exception ignored) {}
}
```

Add tests to `SamuraBackendTest` (helper `backend(...)` uses `homeDir = /tmp/sam-bt-home`; add a small helper):
```java
private static final String TEST_HOME = "/tmp/sam-bt-home";
private static File uniqueProject(String name) {
    File dir = new File(new File(TEST_HOME, "projects"), name + "-" + System.nanoTime());
    assertTrue(dir.mkdirs());
    return dir;
}
```

Tests:
```java
@Test public void coldStartAutoCreatedSessionUsesActiveProject() throws Exception {
    List<String> events = new CopyOnWriteArrayList<>();
    FakeFactory factory = new FakeFactory(events);
    RecordingListener listener = new RecordingListener();
    SessionRegistry registry = new SessionRegistry(new MemStore());
    File project = uniqueProject("cold");
    try {
        registry.setActiveProjectPath(project.getAbsolutePath());
        SamuraBackend backend = backend(events, factory, registry, listener);
        try {
            backend.start();
            await("active session", () -> backend.getActiveSessionId() != null);
            assertEquals(1, factory.server(0).newSessionParams.size());
            assertEquals(project.getAbsolutePath(),
                    factory.server(0).newSessionParams.get(0).optString("cwd", ""));
            assertNull(backend.takeActiveProjectNotice());
        } finally { backend.stop(); }
    } finally { project.delete(); new File(TEST_HOME, "projects").delete(); }
}

@Test public void newSessionForwardsActiveProjectCwd() throws Exception {
    List<String> events = new CopyOnWriteArrayList<>();
    FakeFactory factory = new FakeFactory(events);
    RecordingListener listener = new RecordingListener();
    SessionRegistry registry = new SessionRegistry(new MemStore());
    File project = uniqueProject("sheet");
    try {
        registry.setActiveProjectPath(project.getAbsolutePath());
        SamuraBackend backend = backend(events, factory, registry, listener);
        try {
            backend.start();
            await("active session", () -> backend.getActiveSessionId() != null);
            backend.newSession(backend.activeProjectCwd());
            await("second session", () -> {
                String a = backend.getActiveSessionId();
                return a != null && !a.equals("ses_1");
            });
            List<JSONObject> sent = factory.server(0).newSessionParams;
            assertEquals(project.getAbsolutePath(),
                    sent.get(sent.size() - 1).optString("cwd", ""));
        } finally { backend.stop(); }
    } finally { project.delete(); new File(TEST_HOME, "projects").delete(); }
}

@Test public void missingActiveProjectFallsBackToHomeWithOneShotNotice()
        throws Exception {
    List<String> events = new CopyOnWriteArrayList<>();
    FakeFactory factory = new FakeFactory(events);
    RecordingListener listener = new RecordingListener();
    SessionRegistry registry = new SessionRegistry(new MemStore());
    String gone = new File(new File(TEST_HOME, "projects"),
            "gone-" + System.nanoTime()).getAbsolutePath();
    registry.setActiveProjectPath(gone);
    SamuraBackend backend = backend(events, factory, registry, listener);
    try {
        backend.start();
        await("active session", () -> backend.getActiveSessionId() != null);
        assertEquals(TEST_HOME,
                factory.server(0).newSessionParams.get(0).optString("cwd", ""));
        assertEquals(SamuraBackend.PROJECT_UNAVAILABLE_NOTICE,
                backend.takeActiveProjectNotice());
        assertNull(backend.takeActiveProjectNotice());
        assertNull(registry.getActiveProjectPath());
    } finally {
        backend.stop();
    }
}

@Test public void setActiveProjectRejectsUnselectableKeepingPrevious()
        throws Exception {
    List<String> events = new CopyOnWriteArrayList<>();
    FakeFactory factory = new FakeFactory(events);
    RecordingListener listener = new RecordingListener();
    SessionRegistry registry = new SessionRegistry(new MemStore());
    File project = uniqueProject("sel");
    SamuraBackend backend = backend(events, factory, registry, listener);
    try {
        backend.start();
        await("active session", () -> backend.getActiveSessionId() != null);
        assertTrue(backend.setActiveProject(project.getAbsolutePath()));
        assertEquals(project.getAbsolutePath(), backend.getActiveProjectPath());
        assertFalse(backend.setActiveProject("/tmp/outside-" + System.nanoTime()));
        assertEquals(project.getAbsolutePath(), backend.getActiveProjectPath());
        assertTrue(backend.setActiveProject(TEST_HOME));
        assertNull(backend.getActiveProjectPath());
        List<Projects.Entry> listed = backend.listProjects();
        assertTrue(listed.get(0).home);
        boolean hasProject = false;
        for (Projects.Entry e : listed) {
            if (e.path.equals(project.getAbsolutePath())) hasProject = true;
        }
        assertTrue(hasProject);
    } finally {
        backend.stop();
        project.delete();
        new File(TEST_HOME, "projects").delete();
    }
}

@Test public void existingSessionLoadKeepsRecordedCwd() throws Exception {
    List<String> events = new CopyOnWriteArrayList<>();
    FakeFactory factory = new FakeFactory(events);
    RecordingListener listener = new RecordingListener();
    SessionRegistry registry = new SessionRegistry(new MemStore());
    File project = uniqueProject("existing");
    try {
        registry.setActiveProjectPath(project.getAbsolutePath());
        registry.put(new SessionRegistry.SessionInfo("ses_old", "/tmp/old-cwd", null));
        registry.setActive("ses_old");
        registry.save();
        SamuraBackend backend = backend(events, factory, registry, listener);
        try {
            backend.start();
            await("session loaded", () -> factory.server(0).methods.contains("session/load"));
            assertTrue(factory.server(0).newSessionParams.isEmpty());
            boolean found = false;
            for (JSONObject e : factory.server(0).agentSessions) {
                if ("ses_old".equals(e.optString("sessionId", ""))) {
                    assertEquals("/tmp/old-cwd", e.optString("cwd", ""));
                    found = true;
                }
            }
            assertTrue(found);
        } finally { backend.stop(); }
    } finally { project.delete(); new File(TEST_HOME, "projects").delete(); }
}

@Test public void explicitNewSessionCwdStillVerbatim() throws Exception {
    List<String> events = new CopyOnWriteArrayList<>();
    FakeFactory factory = new FakeFactory(events);
    RecordingListener listener = new RecordingListener();
    SessionRegistry registry = new SessionRegistry(new MemStore());
    SamuraBackend backend = backend(events, factory, registry, listener);
    try {
        backend.start();
        await("active session", () -> backend.getActiveSessionId() != null);
        backend.newSession("/tmp/explicit-cwd");
        await("second session", () -> {
            String a = backend.getActiveSessionId();
            return a != null && !a.equals("ses_1");
        });
        List<JSONObject> sent = factory.server(0).newSessionParams;
        assertEquals("/tmp/explicit-cwd", sent.get(sent.size() - 1).optString("cwd", ""));
        assertNull(registry.getActiveProjectPath());
    } finally {
        backend.stop();
    }
}
```

Note: in `setActiveProjectRejectsUnselectableKeepingPrevious`, the `listProjects().size() == 1` assertion only holds if no other project dir remains under `/tmp/sam-bt-home/projects`; since the `finally` deletes the project after the assert, and tests don't leave other projects behind, it should be 1. If flaky due to leftover dirs from other test classes, replace with `assertTrue(backend.listProjects().stream().allMatch(e -> e.home || !e.path.equals("/tmp/outside"...)))` — prefer asserting Home is present at index 0 and the rejected path is absent. Use:
```java
boolean hasRejected = false;
for (Projects.Entry e : backend.listProjects()) hasRejected |= e.path.contains("outside-");
assertFalse(hasRejected);
```
(Keep it robust.)

- [ ] **Step 2: Run test to verify it fails** (CI compile: methods missing).

- [ ] **Step 3: Implement in `SamuraBackend.java`**

- Add the constant and field `private volatile String pendingProjectNotice;`.
- Helpers:
```java
private File projectsRoot() { return new File(homeDir, "projects"); }

private Projects.Resolution resolveActiveProjectLocked() {
    String stored = registry.getActiveProjectPath();
    Projects.Resolution res = Projects.resolve(stored, homeDir, projectsRoot());
    if (res.fellBack) {
        registry.setActiveProjectPath(null);
        registry.save();
        pendingProjectNotice = PROJECT_UNAVAILABLE_NOTICE;
    }
    return res;
}

public String activeProjectCwd() {
    synchronized (lock) { return resolveActiveProjectLocked().path; }
}

public String takeActiveProjectNotice() {
    synchronized (lock) {
        String n = pendingProjectNotice;
        pendingProjectNotice = null;
        return n;
    }
}

public String getActiveProjectPath() {
    synchronized (lock) {
        resolveActiveProjectLocked();
        return registry.getActiveProjectPath();
    }
}

public boolean setActiveProject(String path) {
    synchronized (lock) {
        String homePath = homeDir == null ? "" : homeDir.getAbsolutePath();
        if (path == null || path.isEmpty() || Projects.isHome(path, homeDir)) {
            registry.setActiveProjectPath(null);
            registry.save();
            return true;
        }
        if (!Projects.isSelectable(path, homeDir, projectsRoot())) return false;
        registry.setActiveProjectPath(path);
        registry.save();
        return true;
    }
}

public List<Projects.Entry> listProjects() {
    synchronized (lock) {
        resolveActiveProjectLocked();
        return Projects.list(homeDir, projectsRoot());
    }
}
```
- Startup validation: in the initialize-ok consumer (around `SamuraBackend.java:936`), before `loadOrNew(h)`:
```java
synchronized (lock) { resolveActiveProjectLocked(); }
```
- `loadOrNew`: replace both `createNewSession(h, homeDir.getPath())` calls (lines ~1121 and ~1125) with `createNewSession(h, activeProjectCwd())`. Loading an existing session is unchanged.
- `newSession(String cwd)` stays unchanged (trusted explicit cwd).
- `save()` in `setActiveProject`/resolve happens under `lock`; `registry` methods synchronize internally.

- [ ] **Step 4: Run test to verify it passes** (CI green).

- [ ] **Step 5: Commit**

```bash
git add app/src/main/java/com/termux/app/backend/SamuraBackend.java app/src/test/java/com/termux/app/backend/SamuraBackendTest.java
git commit -m "feat: active project resolver, startup validation and notice (#31)"
```

---

### Task 4: Service passthroughs + HomeActivity header/creation/notice

**Files:**
- Modify: `app/app/src/main/java/com/termux/app/TermuxService.java`
- Modify: `app/app/src/main/java/com/termux/app/HomeActivity.java`

**Interfaces:**
- Consumes: backend methods from Task 3; `Projects.isHome/shortName` from Task 1.
- Produces in `TermuxService`:
  - `public List<Projects.Entry> getSamuraProjects()` — empty list when backend null.
  - `public String getSamuraActiveProjectPath()` — null when backend null.
  - `public String getSamuraActiveProjectCwd()` — `TermuxConstants.TERMUX_HOME_DIR_PATH` when backend null.
  - `public boolean samuraSetActiveProject(String path)` — false when backend null.
  - `public String takeSamuraProjectNotice()` — null when backend null.
- Produces in `HomeActivity`:
  - fields `private String mActiveProjectPath;` and `private String mActiveProjectNotice;`
  - `private void refreshActiveProjectFromService()`

- [ ] **Step 1: Implement `TermuxService` passthroughs**

Next to `samuraNewSession` / `getSamuraConfigOptions` (~lines 244-310), add the five methods delegating to `mSamuraBackend`, with null-backend fallbacks exactly as in Interfaces (import `com.termux.app.backend.Projects`; `TermuxConstants` is already imported). `samuraSetActiveProject`:
```java
public boolean samuraSetActiveProject(String path) {
    return mSamuraBackend != null && mSamuraBackend.setActiveProject(path);
}
```

- [ ] **Step 2: Implement `HomeActivity` header, creation cwd, notice**

1. Add fields near other state (~275-350): `mActiveProjectPath`, `mActiveProjectNotice`.
2. Add:
```java
private void refreshActiveProjectFromService() {
    if (mService == null) return;
    mActiveProjectPath = mService.getSamuraActiveProjectPath();
    String notice = mService.takeSamuraProjectNotice();
    if (notice != null) mActiveProjectNotice = notice;
    updateHeaderTitle();
}
```
3. `updateHeaderTitle()` (~1395): build `String display = nameForSession(mActiveSessionId);` then
```java
if (mActiveProjectPath != null && !mActiveProjectPath.isEmpty()) {
    String project = Projects.shortName(mActiveProjectPath,
            TermuxConstants.TERMUX_HOME_DIR_PATH);
    if (!"Home".equals(project)) display = display + " · " + project;
}
mTitleText.setText(display);
updateHeadingBlock();
```
(Import `com.termux.app.backend.Projects`.)
4. Call `refreshActiveProjectFromService();` in `tryRegisterListener()` (`HomeActivity.java:932`) after `mListenerRegistered = true;` (before or after `presentPendingPermissionSnapshots()`; put it right after `mListenerRegistered = true;`).
5. Both creation sites (`HomeActivity.java:970` and `:3822`): replace
```java
mService.samuraNewSession(TermuxConstants.TERMUX_HOME_DIR_PATH);
```
with
```java
mService.samuraNewSession(mService.getSamuraActiveProjectCwd());
refreshActiveProjectFromService();
```
6. In `onServiceDisconnected` (~911) reset `mActiveProjectPath = null; mActiveProjectNotice = null;`.
7. Do NOT call `refreshActiveProjectFromService()` from `updateHeaderTitle()` (avoid recursion/hot toasts); do not emit the fallback notice as a status.

- [ ] **Step 3: Verification**

No HomeActivity unit tests exist; verify by reading the diff and controller CI (compile + full unit suite). State explicitly in the task report that on-device header/cwd check is deferred to the APK round.

- [ ] **Step 4: Commit**

```bash
git add app/src/main/java/com/termux/app/TermuxService.java app/src/main/java/com/termux/app/HomeActivity.java
git commit -m "feat: wire active project header and new-session cwd (#31)"
```

---

### Task 5: Sessions sheet project picker section

**Files:**
- Modify: `app/app/src/main/java/com/termux/app/HomeActivity.java`

**Interfaces:**
- Consumes: `TermuxService.getSamuraProjects/getSamuraActiveProjectPath/samuraSetActiveProject/takeSamuraProjectNotice` (Task 4), `Projects.Entry/isHome/shortName` (Task 1).
- Produces: `private void fillProjectRows(LinearLayout container)`, field `private LinearLayout mProjectRows;`.

- [ ] **Step 1: Implement the picker section in `showSessionsSheet`**

1. Add field `private LinearLayout mProjectRows;` beside `mSessionsRows` (~347).
2. At the start of `showSessionsSheet()` (after the `mService == null` guard), call `refreshActiveProjectFromService();`.
3. After `content.addView(rows);` (~3510) and before the New-session button, add:
```java
TextView projectLabel = makeText("Project for new sessions", 13f, mMuteColor);
LinearLayout.LayoutParams projectLabelParams = new LinearLayout.LayoutParams(
    ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
projectLabelParams.setMargins(0, dp(14), 0, dp(6));
projectLabel.setLayoutParams(projectLabelParams);
content.addView(projectLabel);

LinearLayout projectRows = new LinearLayout(this);
projectRows.setOrientation(LinearLayout.VERTICAL);
projectRows.setLayoutParams(new LinearLayout.LayoutParams(
    ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
mProjectRows = projectRows;
fillProjectRows(projectRows);
content.addView(projectRows);
```
This runs before `content.measure(...)` (~3549), so bounded-viewport sizing includes it.
4. Null `mProjectRows` wherever `mSessionsRows` is nulled: the dialog `onDismiss` listener (~3485), `dismissSessionsSheet()` (~3619), and `showSessionsSheet` setup if needed after assigning. (`rebuildSessionsRows` only rebuilds session rows; project rows refresh on selection or next open.)
5. Implement `fillProjectRows(LinearLayout container)`:
```java
private void fillProjectRows(LinearLayout container) {
    container.removeAllViews();
    if (mActiveProjectNotice != null) {
        TextView notice = makeText(mActiveProjectNotice, 12f, mMuteColor);
        LinearLayout.LayoutParams np = new LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        np.setMargins(0, 0, 0, dp(4));
        notice.setLayoutParams(np);
        container.addView(notice);
    }
    if (mService == null) return;
    List<Projects.Entry> entries = mService.getSamuraProjects();
    final String activePath = mService.getSamuraActiveProjectPath();
    final File homeDir = new File(TermuxConstants.TERMUX_HOME_DIR_PATH);
    for (final Projects.Entry entry : entries) {
        final boolean active = entry.home
                ? (activePath == null || activePath.isEmpty()
                        || Projects.isHome(activePath, homeDir))
                : entry.path.equals(activePath);
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);
        row.setMinimumHeight(dp(58));
        row.setPadding(dp(12), dp(8), dp(12), dp(8));
        row.setClickable(true);
        row.setFocusable(true);
        LinearLayout.LayoutParams rowParams = new LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        rowParams.setMargins(0, 0, 0, dp(4));
        row.setLayoutParams(rowParams);

        View dot = new View(this);
        dot.setBackground(circleDrawable(active ? mLeafColor : mLineColor));
        LinearLayout.LayoutParams dotParams = new LinearLayout.LayoutParams(dp(8), dp(8));
        dotParams.setMargins(0, 0, dp(12), 0);
        dot.setLayoutParams(dotParams);
        row.addView(dot);

        LinearLayout texts = new LinearLayout(this);
        texts.setOrientation(LinearLayout.VERTICAL);
        texts.setLayoutParams(new LinearLayout.LayoutParams(0,
            ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        texts.addView(makeText(entry.name, 15f, mInkColor));
        texts.addView(makeText(entry.path, 12f, mMuteColor));
        row.addView(texts);

        row.setOnClickListener(new View.OnClickListener() {
            @Override public void onClick(View v) {
                if (mService == null) return;
                if (mService.samuraSetActiveProject(entry.path)) {
                    mActiveProjectNotice = null;
                    refreshActiveProjectFromService();
                    if (mProjectRows != null) fillProjectRows(mProjectRows);
                    showToast("Project: " + Projects.shortName(
                            entry.path, TermuxConstants.TERMUX_HOME_DIR_PATH));
                } else {
                    showToast("Project unavailable");
                    if (mProjectRows != null) fillProjectRows(mProjectRows);
                }
            }
        });
        container.addView(row);
    }
}
```
(Use the existing `showToast(String)` helper at `HomeActivity.java:3968`. Add imports `java.io.File` and `com.termux.app.backend.Projects` if not already present; `java.util.List` is already imported. Do not dismiss the sheet on selection.)
6. Home entry is always present (from `Projects.list`), so the list is never empty. Tapping a row updates the dot on rebuild; the header suffix updates via `refreshActiveProjectFromService()` → `updateHeaderTitle()`.

- [ ] **Step 2: Verification**

Controller CI green (compile + unit suite). Review against the Review Focus items: rejected tap keeps previous selection, Home trailing slash never duplicates in header, sheet stays open, bounded-viewport measure happens after `fillProjectRows`. On-device check deferred to APK round.

- [ ] **Step 3: Commit**

```bash
git add app/src/main/java/com/termux/app/HomeActivity.java
git commit -m "feat: project picker section in sessions sheet (#31)"
```

---

## Post-tasks verification (controller)

- Full CI run green on `feature/projects`; review package diff against spec.
- Device check (deferred until user downloads master APK): create `files/home/projects/demo`, open Sessions → Project section lists Home + demo; select demo → header shows `… · demo`; New session → prompt runs in demo; relaunch → persists; remove `demo` dir → next start creates in Home and sheet shows `Previous project unavailable — using Home`.
