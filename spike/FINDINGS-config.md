# Config-set + session list/delete dialect spike — findings (issue #18)

**Binary:** CI-published `opencode-2.3.2-aarch64.zip` (release
`opencode-bionic-2.3.2`, dunecache/samura-packages), SHA-256
`ce117b30834b1495322cccb4b247d3b7f344c49048fb16ea44bc9f51d9b4c51e`
(verified). Unzipped layout preserved: `bin/opencode` 0755 (332 MB,
Android 28) + `lib/opencode/libopencode-crhandler.so`. Same env as the
bionic spike (`probe_bionic.env`): scratch HOME/PREFIX, `SHELL=$PREFIX/bin/bash`,
`LD_LIBRARY_PATH`, cert vars, `ANDROID_ROOT=/system`, no proxy/preload.

**Test homes (throwaway, deleted after capture):** auth home —
minimal `.config/opencode/opencode.json` `{"model":"google/gemini-3.5-flash-lite"}`
+ copied `auth.json` (test-only, never committed; all committed fixtures
grep-verified against every key value in the real `auth.json` and
`opencode.json` — 0 hits, no `sk-` strings). No-auth variant: same config,
no `auth.json`.

**Probe:** `spike/probe_config.py` (`BIN`/`HOME_DIR`/`SPIKE_PREFIX` env,
`SPIKE_FIXDIR`/`SPIKE_CWD`/`SPIKE_PROMPT` overrides). Fixtures:
`spike/fixtures-config/` (01–09 + `noauth_*` excerpts; session ids kept).

## Verdicts

| Mechanism | Result |
|---|---|
| `initialize` sessionCapabilities | ✅ `list`/`delete`/`resume`/`close`/`fork`/`additionalDirectories` all advertised (`{}` each) |
| Config-set `session/set_config_option` (mode/model/effort) | ✅ **GO** — primary shape worked on attempt 1 for all three; verified via `session/load` re-read |
| `session/list` | ✅ **GO** — `{}` works; entries carry `title`; `cwd` filter works |
| `session/delete` | ✅ **GO** — `{}` result; gone from list; load → `-32602` |
| Prompt `usage_update` (ring) | ✅ **GO** — `{used, size, cost{amount,currency}}`, `used == prompt-result usage.totalTokens` |
| Title source | `session/list` entries **only** (see §7) |

## 1. initialize

`agentCapabilities.sessionCapabilities` verbatim (`01_initialize.json`):

```json
{"additionalDirectories": {}, "close": {}, "delete": {}, "fork": {}, "list": {}, "resume": {}}
```

plus `loadSession: true`, `_meta.steering.supported: true`,
`agentInfo {name:"OpenCode", version:"2.3.2"}` — identical to bionic spike.

## 2. session/new → configOptions

Result keys are exactly `{sessionId, configOptions}` — no title, no modes
echo (`02_session_new.json`, extracted in `02_session_new_summary.json`).
Session `ses_d86d3a439ffeg3O4uw7252k0tH`, scratch git cwd:

| id (`category`) | currentValue | options |
|---|---|---|
| `model` (`model`) | `google/gemini-3.5-flash-lite` | 387 values (`{value,name}`) — catalog is server/dynamic (bionic spike saw 393) |
| `effort` (`thought_level`) | `default` | `minimal, low, medium, high, default` |
| `mode` (`mode`) | `build` | `build` ("default agent…"), `plan` ("read-only agent…") |

## 3. Config-set — GO (all three options)

Method/params that worked on the **first attempt** (no alternatives needed;
the probe's 3 fallbacks were defined but never exercised):

```json
{"sessionId": "<sid>", "configId": "mode",    "value": "plan"}                       → mode build→plan
{"sessionId": "<sid>", "configId": "model",   "value": "google/gemini-2.5-flash-lite"} → model changed
{"sessionId": "<sid>", "configId": "effort",  "value": "high"}                        → effort default→high}
```
method: `session/set_config_option` (fixtures `03_*`, `05_*`, `05b_*`).

Response shape: `result: {configOptions: [...]}` — the **full refreshed
list with currentValues already updated** in the set response itself.
Verification by `session/load` re-read (`result: {configOptions}` only —
no `sessionId` echo) confirmed each step:

```
initial        {model: google/gemini-3.5-flash-lite, effort: default, mode: build}
after mode     {…, effort: default, mode: plan}
after model    {model: google/gemini-2.5-flash-lite, effort: default, mode: plan}
after effort   {…, effort: high, mode: plan}
```

No `config_option_update` notification was observed on set (supplementary
mini-run: only an `available_commands_update` arrived during the set wait)
— clients should apply the set **result**, not wait for a notification.
(The bundled binary's method map also lists `session/set_mode
{sessionId, modeId}`, but one config path suffices.)

Deviation note: the single prompt (§6) was sent after mode verification
and **before** the model/effort attempts so a new model could not confound
usage capture; all other steps follow ticket order.

## 4. session/list — GO

`session/list` with params `{}` worked immediately (no `cwd`
needed); `{"cwd": <scratch>}` also works and `{"cwd": "/nonexistent-spike-dir"}`
returns an empty page without error (`06_*`, `06b_list_cwd_variants.json`).

Result: `{sessions: [...], nextCursor: "<opaque>"}`. Entry keys exactly
`{sessionId, cwd, title, updatedAt}`:

```json
{"sessionId": "ses_d86d3a439ffeg3O4uw7252k0tH",
 "cwd": "/data/.../tmp-acp-spike-config",
 "title": "Config-spike-ok reply",
 "updatedAt": "2026-12-15T10:08:02.566Z"}
```

Order is newest-first (desc by update time; unfresh second session listed
before sid1). `nextCursor` decodes as base64 JSON
`{"order":"desc","anchor":{"id":"…","time":…,"direction":"next"}}` — treat
as opaque and pass back as `{cursor}` (param name from the binary's bundled
schema `{cwd?, cursor?}`; page-2 pagination itself unexercised — fresh DB
held only 1–2 sessions). Empty pages omit `nextCursor` entirely:
`{"sessions": []}`.

## 5. session/delete — GO

Second session `ses_d86d3996bffecZcO2nokXZ3IOC` created, listed, then:

```json
→ session/delete {"sessionId": "ses_d86d3996bffecZcO2nokXZ3IOC"}
← {"result": {}}
```

Afterwards: absent from `session/list` (`07_list_after_delete.json`, also
`08_final_list.json`), and load fails with the only error this spike hit:

```json
{"error": {"code": -32602,
           "message": "Invalid params: session not found: ses_d86d3996bffecZcO2nokXZ3IOC",
           "data": {"sessionId": "ses_d86d3996bffecZcO2nokXZ3IOC"}}}
```

## 6. Prompt in plan mode + usage (ring) — GO

Prompt `"Reply with exactly: config-spike-ok"` sent with mode=`plan`:
updates `available_commands_update → agent_message_chunk ×2 →
usage_update` (text `config-spike-ok` arrived split across chunks),
result `{"stopReason":"end_turn","usage":{"inputTokens":5821,
"outputTokens":5,"totalTokens":5826},"_meta":{}}` (`04_prompt.json`).
Whether plan mode blocks write tools was out of scope (no tool attempted).

```json
usage_update: {"sessionUpdate":"usage_update","used":5826,"size":1048576,
               "cost":{"amount":0.0019133,"currency":"USD"}}
```

Ring fraction = `used/size`; `used == totalTokens` held in both runs.
`size` is the model's context window (1M here; 200000 for the free
no-auth model, cost `0`). Prompt-result `usage` may also carry
`thoughtTokens` (seen in a no-auth run); `cost` is schema-optional.

## 7. Title source

Titles appear **only in `session/list` entries**. `session/new`
(`{sessionId, configOptions}`), `session/load` (`{configOptions}`) and
set-config results (`{configOptions}`) carry no title in any field or
`_meta`. A `session_info_update {title?, updatedAt?}` update type exists
in the bundled schema but was **never emitted** (0 across both prompts and
mini-runs) — a newly generated title is visible only on re-list.

Observed values: after a successful prompt in the auth home the server
auto-generated a title (`"Config-spike-ok reply"` this run;
`"Config spike test response"` in an earlier run — generated, not the
prompt text). A never-prompted session gets the placeholder
`"New session - 2026-12-15T10:08:02.722Z"` (creation timestamp;
`updatedAt` may be later). In the no-auth home the prompted session kept
its placeholder despite a successful prompt, so title generation evidently
needs an authed model. **No client-side title generation is required** —
render the list title verbatim (prettifying the `New session - …`
placeholder is optional UX polish).

## 8. No-auth variant

With no `auth.json` the configured google model is unavailable; the
server falls back to `opencode/big-pickle` with configOptions
`{model, mode}` — **no `effort`** (effort offerings are model-dependent;
switching model to `opencode/deepseek-v4.1-flash-free` made `effort:
default` appear, then `effort=high` set cleanly). Prompt succeeded on the
free model (`used:4982, size:200000, cost:0`); list/delete shapes identical
(`noauth_02/04/06_*`).

## Implications

- **#19 (config switching):** one call —
  `session/set_config_option {sessionId, configId, value}` — for
  mode/model/effort; apply `result.configOptions` directly (full refresh,
  incl. options appearing/disappearing per model) and optionally confirm
  via `session/load`. Render whatever options the server returns; do not
  hardcode ids' presence (effort may be absent) or model catalogs (387
  values here, drifting).
- **#20 (list/delete):** `session/list {}` first page, desc order; entry
  `{sessionId, cwd, title, updatedAt}` (+ opaque `nextCursor` when
  non-empty — next-page `{cursor}` shape schema-inferred, unproven);
  optional `cwd` filter works. `session/delete {sessionId}` → `{}`;
  deleted ids vanish from list and `session/load` fails `-32602
  "session not found"` — treat that as gone-on-resume. Titles come only
  from list (placeholder-tolerant rendering; title changes surface on
  re-list, not via notification).
- **#22 (ring):** drive from `usage_update {used, size, cost?}` (fallback:
  prompt-result `usage.totalTokens`); fraction `used/size`; `size` varies
  per model (200k…1M observed).

Cleanup: downloaded zip, extracted binary, test-home auth copies and
no-auth fixture copies under the tmp spike dir were removed after capture;
only `spike/probe_config.py`, `spike/fixtures-config/` and this file remain.
