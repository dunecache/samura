# Question-tool ACP probe — findings (issue #47)

**Binary:** local `opencode-minimal` v2.3.2 aarch64 ELF (Android 28,
`/data/data/com.termux/files/home/opencode-minimal/bin/opencode`,
347,993,760 bytes, built by NDK r27c) run with the bionic env from
`probe_bionic.py` (`SPIKE_PREFIX=/data/data/com.termux/files/home/opencode-minimal`,
scratch HOME with copied auth + `model: google/gemini-3.5-flash-lite`).
**Probe:** `spike/probe_question.py` (`SPIKE_ELICIT=1` advertises
`clientCapabilities.elicitation.form`; default matches Samura today).

```
BIN=.../opencode-minimal/bin/opencode \
HOME_DIR=.../scratch-home \
SPIKE_PREFIX=.../opencode-minimal \
python3 spike/probe_question.py                 # no elicitation capability
SPIKE_ELICIT=1 python3 spike/probe_question.py  # form elicitation capability
```

**Fixtures:**
- `fixtures-bionic/prompt_question_no_elicit.json` — current Samura
  capabilities (`fs` + `terminal` only).
- `fixtures-bionic/prompt_question_elicit.json` — with
  `clientCapabilities.elicitation = {"form": {}}`.

Both fixtures are grep-verified free of auth keys / secrets.

## Result

The question tool **is not a permission-like reverse request** (no
`session/request_permission`, no question-specific method). It is exposed
as an **ACP form elicitation**, and only when the client advertises the
capability. Otherwise OpenCode auto-fails the tool and the agent continues.

| Client capability | Wire behavior |
|---|---|
| `elicitation.form` absent (Samura today) | **No reverse request.** `tool_call` (pending) → `tool_call_update` (in_progress, `rawInput.questions`) → `tool_call_update` (`status:"failed"`, `rawOutput.error`: `"The question couldn't be shown to the user in this client. Continue without an answer: make reasonable assumptions and state them, or ask the user in your reply if you can't proceed."`). The turn does **not** block; the agent sends a normal `agent_message_chunk` and ends. |
| `elicitation.form` present | Reverse request **`elicitation/create`** (JSON-RPC id `0`) with `params: {mode:"form", sessionId, toolCallId, message:"Questions", requestedSchema:{...}}`. Replying `{"action":"accept","content":{"q0":"Blue"}}` produces `tool_call_update` (`status:"completed"`, `rawOutput.metadata.answers: [["Blue"]]`) and the agent continues with the answer. |

### Observed reverse request shape (question tool)

```json
{
  "jsonrpc": "2.0",
  "id": 0,
  "method": "elicitation/create",
  "params": {
    "mode": "form",
    "sessionId": "ses_…",
    "toolCallId": "call_…",
    "message": "Questions",
    "requestedSchema": {
      "type": "object",
      "properties": {
        "q0": {
          "type": "string",
          "title": "Color",
          "description": "Which color do you prefer?",
          "oneOf": [
            {"const": "Red", "title": "Red", "description": "The color red (Recommended)"},
            {"const": "Blue", "title": "Blue", "description": "The color blue"}
          ]
        },
        "q0_custom": {
          "type": "string",
          "title": "Color (other)",
          "description": "Type your own answer"
        }
      },
      "required": []
    }
  }
}
```

Accepted response in the fixture:

```json
{"action": "accept", "content": {"q0": "Blue"}}
```

`tool_call_update` completed carries the tool result back to the model:

```json
{
  "sessionUpdate": "tool_call_update",
  "toolCallId": "call_…",
  "status": "completed",
  "content": [{"type": "content", "content": {
    "type": "text",
    "text": "User has answered your questions: \"Which color do you prefer?\"=\"Blue\". You can now continue with the user's answers in mind."
  }}],
  "rawOutput": {"metadata": {"answers": [["Blue"]], "truncated": false}}
}
```

### Binary/source notes (corroborating the wire capture)

- The tool (`opencode.tool.question`) calls the form service (`R.ask`),
  producing a form with `title:"Questions"` and `metadata.kind:"question"`.
- The ACP server maps form events to `elicitation/create` only when
  `clientCapabilities.elicitation.form != null`. Without it, the form is
  cancelled with the “couldn't be shown” message above.
- Supported form conversion: `kind` must be `question` or
  `websearch.provider`; fields may not be `external`/conditional; hidden
  required fields without defaults and sensitive labels
  (`password|passphrase|secret|token|api key|credential|private key`) fall
  back to the unshown message. String options become `oneOf` with `const`;
  custom answers use a sibling `<key>_custom` string; multiselect becomes
  an array of `anyOf` options. Replies other than `accept` cancel the form.

## Recommendation

**Needs backend work** (feasible; not notifiable as-is). A question can be
surfaced and answered much like a permission request once Samura
advertises and handles form elicitation:

1. **Capability:** add `elicitation: {"form": {}}` to
   `clientCapabilities` in `AcpClient.initialize` (`AcpClient.java:75`).
2. **Reverse handler:** handle `elicitation/create` in
   `AcpClient.handleReverse` (`AcpClient.java:298`). Today only
   `session/request_permission` is accepted and everything else gets
   `-32601`; add a pending-elicitation map keyed by JSON-RPC id, expose a
   listener callback + snapshot (like pending permissions), and reply
   `{action:"accept", content:{…}}` or `{action:"cancel"}`. Clear pending
   entries on connection close.
3. **UI:** render a form card/sheet from `requestedSchema` (string
   `oneOf` + `_custom`, array, boolean, number, `required`) and submit the
   content object. `tool_call_update.rawInput.questions` already gives
   display text, while the elicitation schema carries the answer keys.
4. **Notifications/status:** a pending elicitation is a blocking
   “needs you” state, same as a permission: extend pending tracking in
   `AgentStatus`, add a question attention event in `AgentAttention`,
   release the turn wakelock in `TurnWakeLockPolicy` while any elicitation
   is unanswered, and deep-link notifications to the session/request
   (existing `EXTRA_SESSION_ID` / `EXTRA_REQUEST_ID`).
5. **Tests:** `AcpClient` reverse-request test (accept/cancel/unknown),
   form schema parsing/answer mapping tests, policy tests, and replay
   against the captured fixture.

No app code was changed for #47; this is a probe/findings ticket only.
