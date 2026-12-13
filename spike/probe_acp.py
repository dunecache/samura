#!/usr/bin/env python3
"""Throwaway ACP spike against the reference device's opencode binary.

Spawns `ld-musl… opencode-v2-musl.bin acp` with the wrapper's env, speaks
NDJSON JSON-RPC, records every line to spike/fixtures/. Run twice:
  python3 spike/probe_acp.py unauth   # fresh HOME, no credentials
  python3 spike/probe_acp.py auth     # reference HOME (existing auth, test only)
"""
import json, os, select, socket, subprocess, sys, time

PREFIX = os.environ["PREFIX"]
LOADER = f"{PREFIX}/lib/ld-musl-aarch64.so.1"
BIN = f"{PREFIX}/libexec/opencode/opencode-v2-musl.bin"
FIX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")
MODE = sys.argv[1] if len(sys.argv) > 1 else "auth"
PROMPT = sys.argv[2] if len(sys.argv) > 2 else "Reply with exactly: hi"


def save(name, obj):
    with open(os.path.join(FIX, name), "w") as f:
        json.dump(obj, f, indent=2)
    print(f"wrote fixtures/{name}")


def env(home):
    e = dict(os.environ)
    e.update({
        "HOME": home, "PREFIX": PREFIX, "TERM": "xterm-256color",
        "LANG": "en_US.UTF-8", "TMPDIR": f"{home}/tmp", "TEMP": f"{home}/tmp",
        "TMP": f"{home}/tmp", "SHELL": f"{PREFIX}/bin/bash",
        "LD_LIBRARY_PATH": PREFIX + "/lib",
        "LD_PRELOAD": f"{PREFIX}/lib/libresolvefix.so",
        "SSL_CERT_FILE": f"{PREFIX}/etc/tls/cert.pem",
        "NODE_EXTRA_CA_CERTS": f"{PREFIX}/etc/tls/cert.pem",
        "CURL_CA_BUNDLE": f"{PREFIX}/etc/tls/cert.pem",
        "HTTP_PROXY": "http://127.0.0.1:8080", "http_proxy": "http://127.0.0.1:8080",
        "HTTPS_PROXY": "http://127.0.0.1:8080", "https_proxy": "http://127.0.0.1:8080",
        "NO_PROXY": "localhost,127.0.0.1,::1", "no_proxy": "localhost,127.0.0.1,::1",
        "NODE_OPTIONS": "--dns-result-order=ipv4first",
    })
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

    def request(self, method, params, timeout=60):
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
            # reverse request (has id AND method): answer first option
            if "method" in msg and "id" in msg:
                self._answer_reverse(msg)
                continue
            if pred(msg):
                return msg, pending
            pending.append(msg)
        raise TimeoutError(f"timeout, pending={len(pending)} last={self.lines[-3:]}")

    def _answer_reverse(self, msg):
        params = msg.get("params", {})
        opts = params.get("options", [])
        chosen = next((o for o in opts if o.get("kind") == "allow_once"), opts[0] if opts else None)
        outcome = ({"outcome": "selected", "optionId": chosen["optionId"]}
                   if chosen else {"outcome": "cancelled"})
        result = {"outcome": outcome}
        self.lines.append({"dir": "-> (permission answer)", "for": msg["id"],
                           "optionId": chosen.get("optionId") if chosen else None, "result": result})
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

    def collect_until(self, rid, timeout=180):
        """Collect notifications until response rid arrives."""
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


def main():
    home = os.environ["HOME"] if MODE == "auth" else f"{PREFIX}/../home/.samura-spike-unauth"
    home = os.path.abspath(home)
    cwd = f"{home}/tmp-acp-spike"
    os.makedirs(cwd, exist_ok=True)
    if os.environ.get("SPIKE_ASK"):
        cfg = f"{home}/.config/opencode"
        os.makedirs(cfg, exist_ok=True)
        with open(f"{cfg}/opencode.json", "w") as f:
            json.dump({"permission": {"bash": "ask", "edit": "ask"}}, f)
    # ensure a permissive test repo for the shell-tool prompt
    subprocess.run(["git", "init", "-q", cwd], env=env(home))

    # NOTE: spawn BIN directly (kernel PT_INTERP). Explicit loader invocation
    # breaks the binary's self-reexec for its standalone server (/proc/self/exe
    # would be the loader). Samura backend therefore patches PT_INTERP to the
    # dev.samura prefix (equal length) instead of invoking the loader.
    proc = subprocess.Popen([BIN, "acp"], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env(home))
    acp = Acp(proc)
    try:
        init, _ = acp.request("initialize", {
            "protocolVersion": 1,
            "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False},
                                   "terminal": False},
            "clientInfo": {"name": "samura-spike", "version": "0.0.1"},
        })
        print("initialize ->", json.dumps(init)[:600])
        if MODE == "auth":
            save("initialize.json", init)

        created, _ = acp.request("session/new", {"cwd": cwd, "mcpServers": []})
        print("session/new ->", json.dumps(created)[:400])
        sid = created.get("result", {}).get("sessionId")
        if MODE == "auth":
            save("session_new.json", created)
        if not sid:
            save(f"session_new_{MODE}.json", {"response": created, "lines": acp.lines})
            return

        acp.next_id += 1
        rid = acp.next_id
        acp.send({"jsonrpc": "2.0", "id": rid, "method": "session/prompt",
                  "params": {"sessionId": sid, "prompt": [{"type": "text", "text": PROMPT}]}})
        resp, notes = acp.collect_until(rid, timeout=240)
        print("prompt result ->", json.dumps(resp)[:400])
        kinds = [n.get("params", {}).get("update", {}).get("sessionUpdate") for n in notes]
        print("update kinds:", kinds)

        loaded, _ = acp.request("session/load", {"sessionId": sid, "cwd": cwd, "mcpServers": []}, timeout=60)
        print("session/load ->", json.dumps(loaded)[:300])

        if MODE == "auth":
            perm = [l for l in acp.lines if "(permission answer)" in l.get("dir", "")]
            save("prompt.json", {"response": resp, "updateKinds": kinds, "lines": acp.lines})
            save("session_load.json", loaded)
            if perm:
                save("permission_result.json", perm[0])
            else:
                save("permission_result.json", {"note": "no permission request occurred during spike prompts", "lines": acp.lines})
        else:
            save("unauthenticated_prompt.json", {"response": resp, "updateKinds": kinds, "lines": acp.lines})
    finally:
        try:
            proc.terminate(); proc.wait(timeout=5)
        except Exception:
            proc.kill()
        err = proc.stderr.read().decode(errors="replace") if proc.stderr else ""
        print("--- stderr tail ---\n", err[-1500:])


if __name__ == "__main__":
    main()
