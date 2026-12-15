# Home screen — on-device verification (2026-12-15, #23)

Device: reference Android device (arm64), stock Termux (`com.termux`)
coexisting with `dev.samura`. Builds installed over existing data
(same debug signing key): master `388dc2a` (sha256 `883e1413…`) for
most checks; master `50d2863` (sha256 `4ecae29b…`, adds #28 markdown)
for the markdown sample. Evidence gathered via Shizuku shell
(screencap/uiautomator dump/input) plus user manual checks on
2026-12-15. Automation from stock Termux crosses uid boundaries via
the device's Shizuku shell; Samura's own files were never read.

## Proven on device

- **Model switch (#19):** Big Pickle → MiMo-V2.6-Flash Free →
  Muse Ember 1.1 Free, each chip-confirmed by the agent; prompted
  self-report `opencode/muse-ember-1.1-free` matched the chip exactly.
- **Effort switch (#19):** Default → High confirmed; CRT prompt
  answered step-by-step with correct `FINAL 53`.
- **Mode switch + Plan no-write (#19):** Build → Plan confirmed;
  explicit write prompt refused ("I'm in Plan mode, so I can't
  create `samura-plan-test.txt` yet"), no file written and no
  permission card; switched back to Build.
- **Stop retains partial (#21):** mid-stream Stop kept partial output
  (counting stream retained 1…740 with Continue row visible).
- **Continue resumes (#21, user manual):** stopped at 53, Continue
  resumed at 54 in the same session — no restart.
- **Autoscroll follow (#25):** user manual confirms the timeline
  autoscrolls/follows streaming output. (Jump-to-latest pill tap not
  separately confirmed; follow behavior itself verified.)
- **Ring = context sheet (#22/#27):** after a real prompt, ring 1%
  matched sheet "Context is 1% full" (7959 of 1048576 tokens);
  on the compact-counts build the sheet shows `6.1K` / `200K`
  (user manual) consistent with the ring. Ring resets to `—` on a
  fresh session before any prompt.
- **Titles (#20/#24):** sheet lists generated titles (`Model
  identifier check`, `SAMURA23-A`, `Greeting`) with cwd sublines;
  header updated from placeholder `New session` to
  `Integers 1 to 200` after prompting without reopening the sheet.
- **Session switch/delete/relaunch (#20, user manual):** sheet
  switching works; a disposable session deleted from the sheet is
  still gone after relaunch.
- **Sheets visual:** dark body with transparent rounded corners over
  the scrim (no white corners) on sessions/context/effort sheets.
- **Markdown (#28, user manual on `50d2863`):** rich sample renders
  (bold/code/fences/lists/table reported working), with one defect:
  list bullet markers not visible (filed, see below).

## Defects found during verification (filed; fixes for #24–#27 landed)

- #24 Stale session titles after prompting — fixed (prompt-finish
  refresh + placeholder mapping); verified live above.
- #25 Autoscroll stickiness lost mid-stream — fixed (explicit
  stickiness + jump-to-latest); follow verified live above.
- #26 Stale "No session" status after switch — fixed (clear on
  transition); spot-verified via delete→switch flows landing on
  live statuses.
- #27 Raw context token counts — fixed (compact `8K`/`1M` style);
  verified live above (`6.1K`, `200K`).
- #28 follow-ups filed from manual checks: invisible list markers;
  sessions-sheet scroll gesture dismissing instead of scrolling;
  title only refreshing after generation finishes (mid-generation
  refresh), plus #35 (background subagent/shell status), #36
  (remember last manually selected model), #37 (cursor contrast).

## Not covered here (separate tickets)

- #7 remainders: permission approve/deny cards, offline toggle,
  rotation during setup/streaming.
- #16 self-update verification (needs #13/#14/#15 first).
