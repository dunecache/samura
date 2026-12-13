#!/usr/bin/env python3
"""Throwaway bionic ACP spike (issue #2). Spawns Hope's bionic opencode
with a plain bionic env (no proxy, no preload), speaks NDJSON ACP,
records every line to spike/fixtures-bionic/.

Usage:
  BIN=<path> HOME_DIR=<path> python3 spike/probe_bionic.py auth
  BIN=<path> HOME_DIR=<path> python3 spike/probe_bionic.py unauth
Prompt via argv[2]. Env SPIKE_ASK=1 writes permission=ask config.
Env SPIKE_DENY=1 answers first permission with reject.
"""
import json, os, select, subprocess, sys, time

BIN = os.environ["BIN"]
HOME_DIR = os.path.abspath(os.environ["HOME_DIR"])
PREFIX = os.environ.get("SPIKE_PREFIX", os.environ.get("PREFIX", ""))
FIX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures-bionic")
MODE = sys.argv[1] if len(sys.argv) > 1 else "auth"
PROMPT = sys.argv[2] if len(sys.argv) > 2 else "Reply with exactly: hi"
DENY = bool(os.environ.get("SPIKE_DENY"))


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


class Acp:
    def __init__(self, proc):
        self.p = proc
        self.buf = b""
        self.next_id = 0
        self.lines = []
        self.perm_answers = []

    def send(self, obj):
        line = json.dumps(obj)
        self.lines.append({"dir": "->", "msg": obj})
        self.p.stdin.write((line + "\n").encode())
        self.p.stdin.flush()

    def request(self, method, params, timeout=90):
        self.next_id += 1
        rid = self.next_id
        self.send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        return self.wait_for(lambda m: m.get("id") == rid, timeout)

    def notify(self, method, params):
        self.send({"jsonrpc": "2.0", "method": method, "params": params})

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
        if msg.get("method") != "session/request_permission":
            self.lines.append({"dir": "<- (unknown reverse)", "method": msg.get("method")})
            self.send({"jsonrpc": "2.0", "id": msg["id"],
                       "error": {"code": -32601, "message": f"method not found: {msg.get('method')}"}})
            return
        params = msg.get("params", {})
        opts = params.get("options", [])
        if DENY and not self.perm_answers:
            chosen = next((o for o in opts if o.get("kind") == "reject_once"), opts[-1] if opts else None)
        else:
            chosen = next((o for o in opts if o.get("kind") == "allow_once"), opts[0] if opts else None)
        outcome = ({"outcome": "selected", "optionId": chosen["optionId"]}
                   if chosen else {"outcome": "cancelled"})
        result = {"outcome": outcome}
        rec = {"dir": "-> (permission answer)", "for": msg["id"],
               "optionId": chosen.get("optionId") if chosen else None,
               "kind": chosen.get("kind") if chosen else None, "result": result,
               "request": msg}
        self.perm_answers.append(rec)
        self.lines.append(rec)
        self.send({"jsonrpc": "2.0", "id": msg["id"], "result": result})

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
        raise TimeoutError("prompt response never arrived")


def run_prompt(acp, sid, text, tag):
    acp.next_id += 1
    rid = acp.next_id
    acp.send({"jsonrpc": "2.0", "id": rid, "method": "session/prompt",
              "params": {"sessionId": sid, "prompt": [{"type": "text", "text": text}]}})
    resp, notes = acp.collect_until(rid, timeout=300)
    kinds = [n.get("params", {}).get("update", {}).get("sessionUpdate") for n in notes]
    print(f"[{tag}] prompt result ->", json.dumps(resp)[:500])
    print(f"[{tag}] update kinds:", kinds)
    return resp, kinds


def main():
    home = HOME_DIR
    cwd = f"{home}/tmp-acp-spike"
    os.makedirs(cwd, exist_ok=True)
    e = env(home)
    if os.environ.get("SPIKE_ASK"):
        cfg = f"{home}/.config/opencode"
        os.makedirs(cfg, exist_ok=True)
        with open(f"{cfg}/opencode.json", "w") as f:
            json.dump({"permission": {"bash": "ask", "edit": "ask"}}, f)
    subprocess.run(["git", "init", "-q", cwd], env=e)
    proc = subprocess.Popen([BIN, "acp"], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=e, cwd=cwd)
    acp = Acp(proc)
    summary = {"mode": MODE, "deny": DENY, "ask": bool(os.environ.get("SPIKE_ASK"))}
    try:
        init, _ = acp.request("initialize", {
            "protocolVersion": 1,
            "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False},
                                   "terminal": False},
            "clientInfo": {"name": "samura-spike", "version": "0.0.1"},
        }, timeout=90)
        print("initialize ->", json.dumps(init)[:800])
        summary["initialize"] = init
        save(f"initialize_{MODE}.json", init)

        created, _ = acp.request("session/new", {"cwd": cwd, "mcpServers": []})
        print("session/new ->", json.dumps(created)[:500])
        sid = created.get("result", {}).get("sessionId")
        summary["session_new"] = created
        save(f"session_new_{MODE}.json", created)
        if not sid:
            save(f"failed_{MODE}.json", {"summary": summary, "lines": acp.lines})
            return 2

        resp, kinds = run_prompt(acp, sid, PROMPT, "main")
        summary["prompt"] = {"response": resp, "updateKinds": kinds}

        tool_prompt = os.environ.get("SPIKE_TOOL_PROMPT")
        if tool_prompt:
            resp2, kinds2 = run_prompt(acp, sid, tool_prompt, "tool")
            summary["tool_prompt"] = {"response": resp2, "updateKinds": kinds2}

        loaded, _ = acp.request("session/load", {"sessionId": sid, "cwd": cwd, "mcpServers": []}, timeout=90)
        print("session/load ->", json.dumps(loaded)[:500])
        summary["session_load"] = loaded
        save(f"session_load_{MODE}.json", loaded)

        summary["permissions"] = acp.perm_answers
        suffix = ("_deny" if DENY else "_allow") if acp.perm_answers else ""
        tag = os.environ.get("SPIKE_TAG", "")
        name = f"prompt_{MODE}{suffix}{tag}.json"
        save(name, {"summary": summary, "response": resp, "updateKinds": kinds,
                    "lines": acp.lines, "permissions": acp.perm_answers})
        return 0
    finally:
        try:
            proc.terminate(); proc.wait(timeout=5)
        except Exception:
            proc.kill()
        err = proc.stderr.read().decode(errors="replace") if proc.stderr else ""
        print("--- stderr tail ---\n", err[-2000:])
        save(f"stderr_{MODE}.json", {"tail": err[-4000:]})


if __name__ == "__main__":
    sys.exit(main())
