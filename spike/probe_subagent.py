#!/usr/bin/env python3
"""Subagent wire capture (#35 fix round): same ACP harness as
probe_bionic.py, but after the prompt response it idles on the
connection to record asynchronous child-session updates and the
<subagent> completion message. Saves
fixtures-bionic/prompt_subagent_wait.json.
"""
import json, os, select, subprocess, sys, time

BIN = os.environ["BIN"]
HOME_DIR = os.path.abspath(os.environ["HOME_DIR"])
PREFIX = os.environ.get("SPIKE_PREFIX", os.environ.get("PREFIX", ""))
FIX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures-bionic")
PROMPT = sys.argv[1] if len(sys.argv) > 1 else (
    "Use a subagent (the task tool) to count how many times the letter e "
    "appears in the first 50 prime numbers written out. Wait for the "
    "subagent to finish, then reply with its exact count.")
IDLE_SECS = int(os.environ.get("SPIKE_IDLE_SECS", "180"))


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
        raise TimeoutError(f"timeout, pending={len(pending)}")

    def _answer_reverse(self, msg):
        opts = msg.get("params", {}).get("options", [])
        chosen = next((o for o in opts if o.get("kind") == "allow_once"),
                      opts[0] if opts else None)
        outcome = ({"outcome": "selected", "optionId": chosen["optionId"]}
                   if chosen else {"outcome": "cancelled"})
        self.send({"jsonrpc": "2.0", "id": msg["id"], "result": {"outcome": outcome}})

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
            self.record(msg)
            if msg.get("id") == rid:
                return msg, notes
            notes.append(msg)
        raise TimeoutError("prompt response never arrived")

    def collect_idle(self, secs):
        deadline = time.time() + secs
        while time.time() < deadline:
            msg = self._read_one(deadline)
            if msg is None:
                break
            self.record(msg)

    def record(self, msg):
        self.lines.append({"dir": "<-", "msg": msg})
        if "method" in msg and "id" in msg:
            self._answer_reverse(msg)
            return
        p = msg.get("params", {}) if isinstance(msg.get("params"), dict) else {}
        u = p.get("update", {}) if isinstance(p.get("update"), dict) else {}
        kind = u.get("sessionUpdate")
        if kind:
            print(f"  upd sid={p.get('sessionId')} kind={kind} "
                  f"status={u.get('status')} tool={u.get('toolCallId')} "
                  f"title={u.get('title')!r}", flush=True)
        elif msg.get("method"):
            print(f"  msg method={msg.get('method')}", flush=True)


def main():
    home = HOME_DIR
    cwd = f"{home}/tmp-acp-spike"
    os.makedirs(cwd, exist_ok=True)
    e = env(home)
    subprocess.run(["git", "init", "-q", cwd], env=e)
    proc = subprocess.Popen([BIN, "acp"], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=e, cwd=cwd)
    acp = Acp(proc)
    summary = {}
    try:
        init, _ = acp.request("initialize", {
            "protocolVersion": 1,
            "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False},
                                   "terminal": False},
            "clientInfo": {"name": "samura-spike", "version": "0.0.1"},
        }, timeout=90)
        summary["initialize"] = init
        created, _ = acp.request("session/new", {"cwd": cwd, "mcpServers": []})
        sid = created.get("result", {}).get("sessionId")
        summary["session_new"] = created
        print("parent session:", sid)
        if not sid:
            save("prompt_subagent_wait.json", {"summary": summary, "lines": acp.lines})
            return 2
        acp.next_id += 1
        rid = acp.next_id
        acp.send({"jsonrpc": "2.0", "id": rid, "method": "session/prompt",
                  "params": {"sessionId": sid, "prompt": [{"type": "text", "text": PROMPT}]}})
        resp, _ = acp.collect_until(rid, timeout=300)
        summary["prompt"] = resp
        print("prompt done, idling", IDLE_SECS, "s for child/completion updates...")
        acp.collect_idle(IDLE_SECS)
        loaded, _ = acp.request("session/load", {"sessionId": sid, "cwd": cwd, "mcpServers": []}, timeout=90)
        summary["session_load"] = loaded
        save(os.environ.get("SPIKE_FIXTURE_NAME", "prompt_subagent_wait.json"),
             {"summary": summary, "lines": acp.lines})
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
