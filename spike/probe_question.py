#!/usr/bin/env python3
"""Question-tool ACP wire capture (#47). Spawns the bionic opencode
2.3.2 ACP server and forces the agent's `question` tool.

Env:
  BIN, HOME_DIR, SPIKE_PREFIX  same as probe_bionic.py
  SPIKE_ELICIT=1               advertise clientCapabilities.elicitation.form
  SPIKE_FIXTURE_NAME           output fixture basename (default depends on mode)
  SPIKE_PROMPT                 override prompt
  SPIKE_ANSWER_JSON            JSON object returned as elicitation content
"""
import json, os, select, subprocess, sys, time

BIN = os.environ["BIN"]
HOME_DIR = os.path.abspath(os.environ["HOME_DIR"])
PREFIX = os.environ.get("SPIKE_PREFIX", os.environ.get("PREFIX", ""))
FIX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures-bionic")
ELICIT = bool(os.environ.get("SPIKE_ELICIT"))
PROMPT = os.environ.get("SPIKE_PROMPT") or (
    "Use the question tool to ask me which color I prefer. Ask exactly one "
    "question with header 'Color' and two options: Red and Blue. Wait for "
    "my answer, then reply with the color I chose.")
ANSWER_JSON = os.environ.get("SPIKE_ANSWER_JSON")


def save(name, obj):
    os.makedirs(FIX, exist_ok=True)
    with open(os.path.join(FIX, name), "w") as f:
        json.dump(obj, f, indent=2, default=str)
    print(f"wrote fixtures-bionic/{name}")


def env(home):
    e = {
        "HOME": home, "PREFIX": PREFIX, "TERM": "xterm-256color",
        "LANG": "en_US.UTF-8", "TMPDIR": f"{home}/tmp", "TEMP": f"{home}/tmp",
        "TMP": f"{home}/tmp", "SHELL": f"{PREFIX}/bin/bash",
        "PATH": f"{PREFIX}/bin:/data/data/com.termux/files/usr/bin:/system/bin",
        "LD_LIBRARY_PATH": PREFIX + "/lib",
        "SSL_CERT_FILE": f"{PREFIX}/etc/tls/cert.pem",
        "NODE_EXTRA_CA_CERTS": f"{PREFIX}/etc/tls/cert.pem",
        "CURL_CA_BUNDLE": f"{PREFIX}/etc/tls/cert.pem",
        "ANDROID_ROOT": "/system",
    }
    os.makedirs(e["TMPDIR"], exist_ok=True)
    return e


def answer_for(params):
    if ANSWER_JSON:
        return json.loads(ANSWER_JSON)
    schema = params.get("requestedSchema") or {}
    props = schema.get("properties") or {}
    content = {}
    for key, prop in props.items():
        if key.endswith("_custom"):
            continue
        if "oneOf" in prop:
            consts = [o.get("const") for o in prop["oneOf"] if "const" in o]
            if prop.get("type") == "array":
                pick = "Blue" if "Blue" in consts else (consts[:1] or ["Blue"])
                content[key] = pick if isinstance(pick, list) else [pick]
            else:
                content[key] = "Blue" if "Blue" in consts else (consts[0] if consts else "Blue")
        elif prop.get("type") == "array":
            content[key] = ["Blue"]
        elif prop.get("type") == "boolean":
            content[key] = True
        elif prop.get("type") in ("number", "integer"):
            content[key] = 1
        else:
            content[key] = "Blue"
    return content


class Acp:
    def __init__(self, proc):
        self.p = proc
        self.buf = b""
        self.next_id = 0
        self.lines = []
        self.reverse = []

    def send(self, obj):
        self.lines.append({"dir": "->", "msg": obj})
        self.p.stdin.write((json.dumps(obj) + "\n").encode())
        self.p.stdin.flush()

    def request(self, method, params, timeout=90):
        self.next_id += 1
        rid = self.next_id
        self.send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        return self.wait_for(lambda m: m.get("id") == rid, timeout)

    def wait_for(self, pred, timeout):
        deadline = time.time() + timeout
        pending = []
        while time.time() < deadline:
            msg = self._read_one(deadline)
            if msg is None:
                break
            self.lines.append({"dir": "<-", "msg": msg})
            if "method" in msg and "id" in msg:
                self._answer_reverse(msg)
                continue
            if pred(msg):
                return msg, pending
            pending.append(msg)
        raise TimeoutError(f"timeout, pending={len(pending)} last={self.lines[-3:]}")

    def _answer_reverse(self, msg):
        method = msg.get("method")
        if method == "session/request_permission":
            opts = msg.get("params", {}).get("options", [])
            chosen = next((o for o in opts if o.get("kind") == "allow_once"),
                          opts[0] if opts else None)
            outcome = ({"outcome": "selected", "optionId": chosen["optionId"]}
                       if chosen else {"outcome": "cancelled"})
            result = {"outcome": outcome}
            self.reverse.append({"method": method, "request": msg, "result": result})
            self.send({"jsonrpc": "2.0", "id": msg["id"], "result": result})
            return
        if method == "elicitation/create":
            params = msg.get("params", {})
            content = answer_for(params)
            result = {"action": "accept", "content": content}
            self.reverse.append({"method": method, "request": msg, "result": result})
            print("  elicitation/create -> accept", content, flush=True)
            self.send({"jsonrpc": "2.0", "id": msg["id"], "result": result})
            return
        self.reverse.append({"method": method, "request": msg, "unknown": True})
        print("  unknown reverse:", method, flush=True)
        self.send({"jsonrpc": "2.0", "id": msg["id"],
                   "error": {"code": -32601, "message": f"method not found: {method}"}})

    def _read_one(self, deadline):
        while b"\n" not in self.buf:
            left = deadline - time.time()
            if left <= 0:
                return None
            r, _, _ = select.select([self.p.stdout], [], [], left)
            if not r:
                return None
            chunk = os.read(self.p.stdout.fileno(), 65536)
            if not chunk:
                return None
            self.buf += chunk
        line, self.buf = self.buf.split(b"\n", 1)
        line = line.strip()
        if not line:
            return self._read_one(deadline)
        try:
            return json.loads(line)
        except json.JSONDecodeError:
            self.lines.append({"dir": "<- (unparsed)", "raw": line.decode(errors="replace")[:500]})
            return self._read_one(deadline)

    def collect_until(self, rid, timeout=300):
        notes, deadline = [], time.time() + timeout
        while time.time() < deadline:
            msg = self._read_one(deadline)
            if msg is None:
                break
            self.lines.append({"dir": "<-", "msg": msg})
            if "method" in msg and "id" in msg:
                self._answer_reverse(msg)
                continue
            if msg.get("id") == rid:
                return msg, notes
            notes.append(msg)
            self._log(msg)
        raise TimeoutError("prompt response never arrived")

    def collect_idle(self, secs):
        deadline = time.time() + secs
        while time.time() < deadline:
            msg = self._read_one(deadline)
            if msg is None:
                break
            self.lines.append({"dir": "<-", "msg": msg})
            if "method" in msg and "id" in msg:
                self._answer_reverse(msg)
                continue
            self._log(msg)

    def _log(self, msg):
        p = msg.get("params", {}) if isinstance(msg.get("params"), dict) else {}
        u = p.get("update", {}) if isinstance(p.get("update"), dict) else {}
        kind = u.get("sessionUpdate")
        if kind:
            print(f"  upd kind={kind} status={u.get('status')} tool={u.get('toolCallId')} "
                  f"name={u.get('toolName') or u.get('title')!r}", flush=True)


def main():
    home = HOME_DIR
    cwd = f"{home}/tmp-acp-spike-question"
    os.makedirs(cwd, exist_ok=True)
    e = env(home)
    subprocess.run(["git", "init", "-q", cwd], env=e)
    proc = subprocess.Popen([BIN, "acp"], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=e, cwd=cwd)
    acp = Acp(proc)
    summary = {"mode": "elicit" if ELICIT else "no_elicit"}
    caps = {"fs": {"readTextFile": False, "writeTextFile": False}, "terminal": False}
    if ELICIT:
        caps["elicitation"] = {"form": {}}
    try:
        init, _ = acp.request("initialize", {
            "protocolVersion": 1,
            "clientCapabilities": caps,
            "clientInfo": {"name": "samura-spike-question", "version": "0.0.1"},
        }, timeout=90)
        summary["initialize"] = init
        created, _ = acp.request("session/new", {"cwd": cwd, "mcpServers": []})
        sid = created.get("result", {}).get("sessionId")
        summary["session_new"] = created
        print("session:", sid, flush=True)
        if not sid:
            save(os.environ.get("SPIKE_FIXTURE_NAME", "prompt_question_failed.json"),
                 {"summary": summary, "lines": acp.lines, "reverse": acp.reverse})
            return 2
        acp.next_id += 1
        rid = acp.next_id
        acp.send({"jsonrpc": "2.0", "id": rid, "method": "session/prompt",
                  "params": {"sessionId": sid, "prompt": [{"type": "text", "text": PROMPT}]}})
        resp, _ = acp.collect_until(rid, timeout=300)
        summary["prompt"] = resp
        acp.collect_idle(5)
        loaded, _ = acp.request("session/load", {"sessionId": sid, "cwd": cwd, "mcpServers": []}, timeout=90)
        summary["session_load"] = loaded
        name = os.environ.get("SPIKE_FIXTURE_NAME") or (
            "prompt_question_elicit.json" if ELICIT else "prompt_question_no_elicit.json")
        save(name, {"summary": summary, "lines": acp.lines, "reverse": acp.reverse})
        print("reverse methods:", [r["method"] for r in acp.reverse], flush=True)
        return 0
    finally:
        try:
            proc.terminate(); proc.wait(timeout=5)
        except Exception:
            proc.kill()
        err = proc.stderr.read().decode(errors="replace") if proc.stderr else ""
        print("--- stderr tail ---\n", err[-1500:])


if __name__ == "__main__":
    sys.exit(main())
