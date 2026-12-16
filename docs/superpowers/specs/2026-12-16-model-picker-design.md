# Model picker — providers, search, and recent models

Date: 2026-12-16 · Status: approved direction (last-used Recent; flat search)
Tickets: #45 (this feature) · #44 (pinning, blocked by #45)
Scope: reorganize the model picker sheet. Effort picker unchanged.

## Why

The model picker today is one flat sheet (`HomeActivity.showConfigPicker`,
~1191): heading + `RecyclerView` of every option, opening scrolled to the
current row. The captured fixture lists 29 models (google×18, opencode×11);
the code warns of ~387 once more providers are authenticated. Finding "that
Gemini" means scrolling a providerless wall of names.

The provider is already in every model id (`google/gemini-…`,
`opencode/…-free`), and adding a provider needs no app work: the user runs
`opencode auth login` in the terminal and the agent reports that provider's
models in its config options. So this feature is purely picker organization.

User calls (2026-12-16): **Recent = last-used**, automatic, no management;
**search replaces grouping** while typing (flat results); **pinning is a
follow-up** (#44), not part of this build.

## What it looks like

```
┌────────────────────────────────────────┐
│ Model                                  │
│ ┌────────────────────────────────────┐ │
│ │ 🔍 gemini                          │ │  ← EditText, autofocused
│ └────────────────────────────────────┘ │
│ RECENT                                 │
│ ● google/Gemini 3.5 Flash Lite         │  ← current: leaf dot + raised row
│   opencode/Muse Ember 1.1 Free        │
│   google/Gemini 2.5 Flash-Lite         │
│ GOOGLE                                 │
│   google/Gemini Flash-Lite Latest      │
│   google/Gemini 3.1 Pro Preview        │
│   …                                    │
│ OPENCODE                               │
│   opencode/Big Pickle                  │
│   …                                    │
└────────────────────────────────────────┘
```

Empty query → Recent + provider groups. Non-empty query → flat results
(all providers, agent order), provider visible as the muted value line
under each label (existing row anatomy). No match → one mute
"No models match “<query>”" row; never a blank sheet.

Section headers are the existing quiet vocabulary: mute, small-caps style
(uppercase text, letter-spaced if cheap), no card, no divider chrome.

## Approaches considered

1. **Sections + search field inside the existing sheet (chosen).** Minimal
   new surface: reuse `showConfigPicker`'s sheet, `ConfigPickerAdapter`
   row anatomy, and the confirmed-only switch path. Everything user-visible
   is section/search state, not new navigation.
2. **Two-step: provider list → model list.** Tap a provider, then its
   models. Rejected: two taps to the common case, Recent/search bolted on
   awkwardly, back-navigation friction in a bottom sheet.
3. **Flat list + search only.** Rejected: search-only still makes browsing
   ~387 rows a wall; grouping is what makes the un-searched state scannable.
4. **Tabs per provider.** Rejected: tab chrome fights the quiet sheet;
   horizontal tab overflow at many providers; search across tabs unclear.

## How it works

### Pure logic — new `home/ModelPicker.java`

All decisions extracted (same pattern as `ConfigChips`/`PromptError`),
unit-tested without views:

- `providerOf(String modelId)` — substring before the first `/`; no slash
  → the whole id is its own provider. Null/empty → "" (grouped under a
  fallback header handled by the caller; values from the agent always
  have ids, this is just total-function safety).
- `recent(List<String> history, List<ConfigOptionValue> options)` —
  history order (most-recent-first), deduped, filtered to values present
  in `options`, capped at `RECENT_LIMIT = 5`.
- `sections(List<ConfigOptionValue> options, List<String> recentValues)` —
  ordered list of sections: `Recent` (from `recent(...)`, omitted when
  empty) then one section per provider in first-appearance order of the
  agent's option list; models keep agent order within a group. A model
  in Recent **also** stays in its provider group (duplication is fine —
  Recent is a shortcut, groups are the full inventory; the #44 pinning
  design may dedupe later, not here).
- `matches(option, query)` — case-insensitive substring on label **or**
  value, plus every whitespace-separated query token must match the
  combined label+value haystack (AND-of-tokens). Empty/blank query →
  matches everything (caller uses sections instead).
- `searchResults(options, query)` — agent order, filtered by `matches`.

Section/row model for the adapter: a flat `List<Object>` of header
markers + values is enough (two view types), built by `ModelPicker`
helpers so the adapter stays dumb.

### Persistence — `SessionRegistry` + confirmed-switch hook

- `KEY_RECENT_MODELS = "sessions.recentModels.v1"`: JSON array of model
  ids, most-recent-first. `getRecentModelIds()` (immutable copy) /
  `recordRecentModel(String id)` — dedupe-to-front, cap 8 stored
  (display cap 5; storage headroom so filters against a session's
  options can still surface 5). Loaded/cleared with siblings in
  `load()`/`save()`; corrupt → empty, never throws.
- Update site: `SamuraBackend.setConfigOption` success branch, next to
  the #36 remembered-model write (`registry.setRememberedModelId(value)`
  at ~384): when `MODEL_CONFIG_ID.equals(configId)`, also
  `registry.recordRecentModel(value)` + the same `registry.save()`.
  Confirmed-only, manual-only by construction (the internal #36 apply
  on creation bypasses `setConfigOption` — it must NOT reorder Recent;
  verify and pin with a test). Re-tapping the already-current row does
  NOT record (no switch is issued, nothing is confirmed — Recent
  tracks confirmed switches only; if the current model was reached by
  load/creation it simply isn't in Recent until actually switched to).
  `recordRecentModel(null/"")` is a no-op (history is append-only
  recency, not a settable slot like the remembered model).
- Read site: HomeActivity already reaches the registry indirectly via
  `TermuxService` — add `getSamuraRecentModelIds()` mirroring
  `getSamuraConfigOptions`. (No new SharedPreferences file; same store.)

### Rendering — `HomeActivity.showConfigPicker` (model only)

- For `ConfigChips.ID_MODEL`: heading stays; add a search `EditText`
  under the heading (existing composer styling tokens, single line,
  hint "Search models", autofocus + keyboard on open via
  `requestFocus` + show-soft-input, IME done/search action dismisses
  keyboard only). For effort: byte-identical sheet as today.
- Adapter becomes section-aware for model: view types HEADER / ROW.
  Header rows: mute 12sp uppercase provider name (or "Recent"), 44dp+
  min height is NOT required (non-interactive), padding aligned with
  row text start. Rows keep current anatomy exactly (dot, label,
  value line, raised bg + MEDIUM for current).
- Query changes rebuild the flat list (sections↔results) on the main
  thread; the list source is ≤ ~400 items, filtering is trivial —
  still no eager view inflation (RecyclerView binding unchanged).
- Open behavior: with an empty query the list starts at the top
  (Recent first). `scrollToPosition(currentIndex)` is dropped for
  model — the current model is visible in Recent when recently picked,
  else one section down; documented tradeoff vs. today's
  scroll-to-current. (If Recent is empty on first ever open, top =
  first provider group, current dotted wherever it sits.)
- Selection: row tap behavior identical in all modes (dismiss →
  `mInFlight` ignore → stale-session guard → `requestConfigChange`).
  Search field must not break the #42 mid-prompt rule: the picker
  cannot open mid-prompt (existing guard), and a prompt cannot start
  while the sheet is up (composer covered) — no new guard needed;
  keep the row-tap `mInFlight` check as-is.

## Non-goals

- No pinning/favorites UI (#44, blocked by this).
- No provider management (no auth flow, no enable/disable toggles) —
  providers appear iff the agent reports them.
- No effort-picker changes; no model metadata beyond agent-reported
  label/value (no pricing/context icons invented).
- No cross-session "used" tracking beyond confirmed manual switches
  (loads/creations don't reorder Recent).

## Tests (CI-only, existing patterns)

- `ModelPickerTest`: providerOf (slash / no-slash / edge); recent
  ordering, dedupe, cap-5 display vs cap-8 storage, filtering against
  absent options; sections ordering (Recent omitted when empty,
  provider first-appearance order, agent order within group,
  recent-duplicated-in-group); matches (label hit, value hit,
  multi-token AND, case-insensitive, blank query); searchResults
  order preservation.
- `SessionRegistryTest`: recent round-trip, dedupe-to-front, cap,
  corrupt → empty, null/empty record is a no-op.
- `SamuraBackendTest`: confirmed manual switch records recent;
  failed/stale switch does not; internal #36 apply does not reorder.
- No device claim without an APK round.

## Files touched

- Create: `app/.../home/ModelPicker.java` (+ `ModelPickerTest.java`)
- Modify: `app/.../backend/SessionRegistry.java` (recent persistence)
- Modify: `app/.../backend/SamuraBackend.java` (record on confirmed switch)
- Modify: `app/.../TermuxService.java` (`getSamuraRecentModelIds()` passthrough)
- Modify: `app/.../HomeActivity.java` (search field, section adapter for model)
- Extend: `SessionRegistryTest.java`, `SamuraBackendTest.java`

## Commit + branch hygiene

Parent repo: this spec. App repo: fresh branch from current master
(`feature/model-picker`), commits tagged `(#45)`; no local builds.
