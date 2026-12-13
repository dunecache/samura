# Bionic ACP spike — findings (issue #2)

**Binary:** Hope2333 `opencode_2.3.2_aarch64.deb` (release `Push261128`),
SHA-256 `0f90b68ae3492ea7f1318e34f9d29a516a90c8d6a60a95c321e32b4fd226cedf`
(verified against upstream `SHA256SUMS.txt`). Extracted `bin/opencode`
(332 MB, `for Android 28`, `/system/bin/linker64`, `DT_NEEDED
libopencode-crhandler.so`, `RUNPATH $ORIGIN/../lib/opencode`) + shim
(8.4 KB). Plain exec, no loader, no `PT_INTERP` patch.

**Env (samura bionic proposal):** HOME/PREFIX in scratch prefix,
`SHELL=$PREFIX/bin/bash`, `LD_LIBRARY_PATH=$PREFIX/lib`, cert vars,
`ANDROID_ROOT=/system`, PATH incl. bootstrap bin. **No** `LD_PRELOAD`,
**no** proxy vars, **no** `NODE_OPTIONS`. Shim found via RUNPATH.

**Provider note (spike-only, not a binary property):** the reference
config's apinex model sends `max_tokens=128000` → provider 402 quota.
Direct API works with sane `max_tokens` (proven). Spike home used
`google/gemini-3.5-flash-lite` (works) + copied `auth.json` (test-only,
never committed; fixtures grep-verified key-free). Unauth home had no
`auth.json` → prompt returned readable `provider.invalid-request`
error, backend-survivable. `session/new` occasionally returned
transient `ServiceUnavailableError` (retried; recorded in history only).

## Results

| Check | Result |
|---|---|
| `initialize` (protocol 1) | ✅ `agentCapabilities` **identical** to musl 2.2.2; only delta: top-level `_meta.steering.supported`. `AcpClient` unchanged. |
| `session/new` (`sessionId`+`configOptions`) | ✅ same shape |
| `session/load` | ✅ same shape; replay includes `user_message_chunk` + updates |
| Text prompt streaming | ✅ `available_commands_update → agent_message_chunk → usage_update`, `stopReason=end_turn` |
| Shell tool (`echo hi-from-spike`, bash=ask) | ✅ `tool_call`/`tool_call_update` → permission → completed with bootstrap bash output `hi-from-spike`, then `agent_message_chunk` |
| Permission **allow_once** | ✅ answered `{outcome:{outcome:"selected",optionId}}` → tool ran |
| Permission **reject_once** | ✅ answered `reject` → prompt `stopReason=cancelled`, session survived, load worked |
| Unauthenticated prompt | ✅ readable error object, no hang/crash (existing `onStatus` path) |
| Musl session loaded under bionic | ✅ `ses_d933b90dfffePfmKySLvkFtYI9` loaded (configOptions returned); state DB compatible across 2.2.2→2.3.2 |

## Verdict

**GO.** Bionic 2.3.2 speaks the exact ACP dialect `AcpClient` already
implements; no client changes needed for the swap tickets (#5). Musl
stack deletion (#6) is unblocked once #5 lands. Fixtures:
`spike/fixtures-bionic/` (`initialize`, `session_new`, `session_load`,
`prompt_allow`, `prompt_deny`, `prompt_unauth`, `permission_result`,
`crossversion_musl_load`). Probe: `spike/probe_bionic.py`
(`BIN`/`HOME_DIR`/`SPIKE_PREFIX` env; `SPIKE_DENY=1` for reject path).
