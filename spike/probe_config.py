#!/usr/bin/env python3
"""Throwaway config/list/delete ACP spike (issue #18). Spawns the CI-published
bionic opencode 2.3.2, speaks NDJSON ACP, records every step verbatim to
spike/fixtures-config/.

Proves, against the live binary:
  1. initialize        -> agentCapabilities.sessionCapabilities shapes
  2. session/new       -> configOptions (model/effort/mode ids + currentValues)
  3. session/set_config_option (mode=plan, then model, then effort) ->
     accepted? verified via session/load re-read (alternatives tried only
     if primary errors; effort only if the option is offered for the
     current model)
  4. session/list      -> {} then {"cwd": ...} if error suggests;
     cwd-filter variants recorded as 06b_list_cwd_variants.json
  5. session/delete    -> deleted id gone from list + load errors
  6. one text prompt   -> usage_update shape (used/size/cost) for the ring
  7. title source      -> list entries / *_info updates / new+load results

Execution-order note: the single prompt is sent right after mode-change
verification and BEFORE the model-change attempt, so a risky new model
cannot confound the usage_update capture. All other steps follow ticket
order. See FINDINGS-config.md.

Usage:
  BIN=<path> HOME_DIR=<path> python3 spike/probe_config.py
Env:
  BIN          (req) path to extracted bin/opencode
  HOME_DIR     (req) fresh test HOME (.config/opencode/opencode.json with
               model google/gemini-3.5-flash-lite + copied auth.json;
               test-only, never commit the auth copy)
  SPIKE_PREFIX / PREFIX  Termux prefix (default $PREFIX env or /usr)
  SPIKE_CWD    scratch git cwd for session/new (default $HOME_DIR/tmp-acp-spike-config)
  SPIKE_FIXDIR fixture output dir (default spike/fixtures-config)
  SPIKE_PROMPT prompt text (default "Reply with exactly: config-spike-ok")
"""
import json, os, select, subprocess, sys, time

BIN = os.environ["BIN"]
HOME_DIR = os.path.abspath(os.environ["HOME_DIR"])
PREFIX = os.environ.get("SPIKE_PREFIX", os.environ.get("PREFIX", "/data/data/com.termux/files/usr"))
FIX = os.environ.get("SPIKE_FIXDIR") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures-config")
CWD = os.path.abspath(os.environ.get("SPIKE_CWD") or f"{HOME_DIR}/tmp-acp-spike-config")
PROMPT = os.environ.get("SPIKE_PROMPT", "Reply with exactly: config-spike-ok")


def save(name, obj):
    os.makedirs(FIX, exist_ok=True)
    with open(os.path.join(FIX, name), "w") as f:
        json.dump(obj, f, indent=2, default=str)
    print(f"wrote {os.path.basename(FIX)}/{name}")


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
    """Copied from probe_bionic.py (allow_once permissions)."""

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


def run_prompt(acp, sid, text):
    acp.next_id += 1
    rid = acp.next_id
    mark = len(acp.lines)
    acp.send({"jsonrpc": "2.0", "id": rid, "method": "session/prompt",
              "params": {"sessionId": sid, "prompt": [{"type": "text", "text": text}]}})
    resp, notes = acp.collect_until(rid, timeout=300)
    return resp, notes, acp.lines[mark:]


def options_of(result):
    return (result or {}).get("configOptions") or []


def currents(result):
    return {co.get("id"): co.get("currentValue") for co in options_of(result)}


def values_for(result, cid):
    for co in options_of(result):
        if co.get("id") == cid:
            return [o.get("value") for o in (co.get("options") or [])]
    return []


def config_summary(result):
    out = []
    for co in options_of(result):
        entry = {k: co[k] for k in ("id", "name", "category", "type", "currentValue") if k in co}
        opts = co.get("options") or []
        entry["nOptions"] = len(opts)
        if co.get("id") in ("mode", "effort"):
            entry["options"] = opts
        elif opts:
            entry["firstOptions"] = opts[:3]
        out.append(entry)
    return {"sessionId": (result or {}).get("sessionId"), "currents": currents(result),
            "configOptions": out}


def is_error(resp):
    return isinstance(resp, dict) and "error" in resp


def try_request(acp, method, params, timeout=90):
    """Recorded request; TimeoutError becomes a recorded fixture, not a crash."""
    try:
        resp, _ = acp.request(method, params, timeout=timeout)
        return {"request": {"method": method, "params": params}, "response": resp}
    except TimeoutError as e:
        return {"request": {"method": method, "params": params},
                "response": {"timeout": str(e)[:500]}}


def main():
    home = HOME_DIR
    cwd = CWD
    os.makedirs(cwd, exist_ok=True)
    e = env(home)
    subprocess.run(["git", "init", "-q", cwd], env=e)
    proc = subprocess.Popen([BIN, "acp"], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=e, cwd=cwd)
    acp = Acp(proc)
    S = {}  # summary
    try:
        # 1. initialize
        init_rec = try_request(acp, "initialize", {
            "protocolVersion": 1,
            "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False},
                                   "terminal": False},
            "clientInfo": {"name": "samura-spike-config", "version": "0.0.1"},
        })
        init = init_rec["response"]
        save("01_initialize.json", init)
        caps = (init.get("result") or {}).get("agentCapabilities") or {}
        S["initialize"] = {"sessionCapabilities": caps.get("sessionCapabilities"),
                           "loadSession": caps.get("loadSession"),
                           "error": init.get("error")}
        print("initialize sessionCapabilities ->", caps.get("sessionCapabilities"))
        if is_error(init) or "timeout" in init:
            save("09_summary.json", S)
            return 2

        # 2. session/new (+ one retry on transient error, per bionic finding)
        new_rec = try_request(acp, "session/new", {"cwd": cwd, "mcpServers": []})
        if is_error(new_rec["response"]):
            print("session/new error (retrying once):", new_rec["response"].get("error"))
            time.sleep(2)
            new_rec = try_request(acp, "session/new", {"cwd": cwd, "mcpServers": []})
        new_resp = new_rec["response"]
        save("02_session_new.json", new_resp)
        sid = (new_resp.get("result") or {}).get("sessionId")
        S["session_new"] = config_summary(new_resp.get("result"))
        save("02_session_new_summary.json", S["session_new"])
        print("session/new currents ->", S["session_new"]["currents"], "sid:", sid)
        if not sid:
            save("09_summary.json", S)
            return 2
        initial_currents = dict(S["session_new"]["currents"])
        model_values = [o.get("value") for co in options_of(new_resp.get("result"))
                        if co.get("id") == "model" for o in (co.get("options") or [])]
        last_result = new_resp.get("result")

        # 3a. set_config mode=plan (primary shape, then <=3 alternatives on error)
        attempts = [
            ("session/set_config_option", {"sessionId": sid, "configId": "mode", "value": "plan"}),
            ("session/set_config_option", {"sessionId": sid, "optionId": "mode", "value": "plan"}),
            ("session/set_mode", {"sessionId": sid, "modeId": "plan"}),
            ("session/setConfigOption", {"sessionId": sid, "configId": "mode", "value": "plan"}),
        ]
        winner = None
        for i, (method, params) in enumerate(attempts, start=1):
            rec = try_request(acp, method, params)
            rec["attempt"] = i
            save(f"03_setconfig_mode_attempt{i}.json", rec)
            print(f"[set-mode #{i}] {method} {params} ->", json.dumps(rec["response"])[:400])
            if not is_error(rec["response"]) and "timeout" not in rec["response"]:
                winner = {"index": i, "method": method, "params": params, "response": rec["response"]}
                break
        S["mode_change"] = {"winner": (None if winner is None else
                                       {"index": winner["index"], "method": winner["method"],
                                        "params": winner["params"]}),
                            "resultCurrents": currents(winner["response"].get("result")) if winner else None}
        if winner:
            load_rec = try_request(acp, "session/load", {"sessionId": sid, "cwd": cwd, "mcpServers": []})
            save("03_load_after_mode.json", load_rec["response"])
            last_result = load_rec["response"].get("result")
            S["mode_change"]["loadCurrents"] = currents(last_result)
            print("[verify load after mode] currents:", S["mode_change"]["loadCurrents"])

        # 6 (early). one text prompt -> usage_update + info/config notifications
        try:
            resp, notes, seg = run_prompt(acp, sid, PROMPT)
            kinds = [(n.get("params") or {}).get("update", {}).get("sessionUpdate") for n in notes]
            usage = [n["params"]["update"] for n in notes
                     if ((n.get("params") or {}).get("update") or {}).get("sessionUpdate") == "usage_update"]
            info = [n["params"]["update"] for n in notes
                    if ((n.get("params") or {}).get("update") or {}).get("sessionUpdate") == "session_info_update"]
            cfgo = [n["params"]["update"] for n in notes
                    if ((n.get("params") or {}).get("update") or {}).get("sessionUpdate") == "config_option_update"]
            save("04_prompt.json", {"prompt": PROMPT, "response": resp, "updateKinds": kinds,
                                    "usageUpdates": usage, "sessionInfoUpdates": info,
                                    "configOptionUpdates": cfgo, "lines": seg})
            S["prompt"] = {"response": resp, "updateKinds": kinds, "usageUpdates": usage,
                           "sessionInfoUpdates": info,
                           "configOptionUpdateCurrents": [currents(u) for u in cfgo]}
            print("[prompt] kinds:", kinds)
            print("[prompt] usage:", usage)
            print("[prompt] session_info:", info)
        except TimeoutError as ex:
            S["prompt"] = {"timeout": str(ex)[:500]}
            save("04_prompt.json", S["prompt"])
            print("[prompt] TIMEOUT", ex)

        # 3b. set_config model (one attempt, same shape as the winning mode call)
        if winner:
            cur_model = initial_currents.get("model")
            target = next((v for v in model_values
                           if v == "google/gemini-2.5-flash-lite" and v != cur_model), None)
            if target is None:
                target = next((v for v in model_values
                               if v.startswith("google/gemini-") and v != cur_model), None)
            if target is None:
                target = next((v for v in model_values if v != cur_model), None)
            if target is None:
                S["model_change"] = {"skipped": "no alternative model value in options"}
                save("05_setconfig_model_attempt1.json", S["model_change"])
                target = None
            if target is not None:
                wp = winner["params"]
                if "configId" in wp:
                    mparams = {"sessionId": sid, "configId": "model", "value": target}
                elif "optionId" in wp:
                    mparams = {"sessionId": sid, "optionId": "model", "value": target}
                else:  # winner was session/set_mode; model needs set_config_option shape
                    mparams = {"sessionId": sid, "configId": "model", "value": target}
                mrec = try_request(acp, "session/set_config_option" if winner["method"] == "session/set_mode"
                                   else winner["method"], mparams)
                mrec["target"] = target
                mrec["targetInOptions"] = target in model_values
                save("05_setconfig_model_attempt1.json", mrec)
                print("[set-model] ->", target, json.dumps(mrec["response"])[:400])
                S["model_change"] = {"target": target, "targetInOptions": target in model_values,
                                     "request": mrec["request"], "response": mrec["response"]}
                if not is_error(mrec["response"]) and "timeout" not in mrec["response"]:
                    lrec = try_request(acp, "session/load", {"sessionId": sid, "cwd": cwd, "mcpServers": []})
                    save("05_load_after_model.json", lrec["response"])
                    last_result = lrec["response"].get("result")
                    S["model_change"]["loadCurrents"] = currents(last_result)
                    print("[verify load after model] currents:", S["model_change"]["loadCurrents"])

        # 3c. set_config effort (one attempt, only if offered for current model)
        if winner:
            eff_values = values_for(last_result, "effort")
            cur_effort = currents(last_result).get("effort")
            etarget = next((v for v in ("high",) if v in eff_values and v != cur_effort), None)
            if etarget is None:
                etarget = next((v for v in eff_values if v != cur_effort), None)
            if etarget is None:
                S["effort_change"] = {"skipped": "effort not offered for current model",
                                      "offeredValues": eff_values, "current": cur_effort}
                save("05b_setconfig_effort_attempt1.json", S["effort_change"])
            else:
                wp = winner["params"]
                if "configId" in wp:
                    eparams = {"sessionId": sid, "configId": "effort", "value": etarget}
                elif "optionId" in wp:
                    eparams = {"sessionId": sid, "optionId": "effort", "value": etarget}
                else:
                    eparams = {"sessionId": sid, "configId": "effort", "value": etarget}
                erec = try_request(acp, "session/set_config_option" if winner["method"] == "session/set_mode"
                                   else winner["method"], eparams)
                erec["target"] = etarget
                save("05b_setconfig_effort_attempt1.json", erec)
                print("[set-effort] ->", etarget, json.dumps(erec["response"])[:300])
                S["effort_change"] = {"target": etarget, "request": erec["request"],
                                      "response": erec["response"]}
                if not is_error(erec["response"]) and "timeout" not in erec["response"]:
                    elrec = try_request(acp, "session/load", {"sessionId": sid, "cwd": cwd, "mcpServers": []})
                    save("05b_load_after_effort.json", elrec["response"])
                    S["effort_change"]["loadCurrents"] = currents(elrec["response"].get("result"))
                    print("[verify load after effort] currents:", S["effort_change"]["loadCurrents"])

        # 4. session/list ({} first, {"cwd": cwd} on error; winner reused later)
        def do_list(fname, variants):
            used = None
            last = None
            for params in variants:
                rec = try_request(acp, "session/list", params, timeout=60)
                last = rec["response"]
                print(f"[list {fname}] params={params} ->", json.dumps(last)[:600])
                if not is_error(last) and "timeout" not in last:
                    used = params
                    break
            save(fname, {"variantsTried": variants, "paramsWorked": used, "response": last})
            return last, used

        list_resp, list_params = do_list("06_session_list.json", [{}, {"cwd": cwd}])
        sessions = ((list_resp.get("result") or {}).get("sessions") if isinstance(list_resp, dict) else None)
        S["list"] = {"paramsWorked": list_params, "response": list_resp,
                     "titles": [s.get("title") for s in (sessions or [])]}
        list_variants = [list_params] if list_params is not None else [{}, {"cwd": cwd}]
        cwd_vars = {}
        for tag, params in (("withCwd", {"cwd": cwd}), ("badCwd", {"cwd": "/nonexistent-spike-dir"})):
            rec = try_request(acp, "session/list", params, timeout=60)
            cwd_vars[tag] = rec["response"]
            print(f"[list cwd-variant {tag}] params={params} ->", json.dumps(rec["response"])[:300])
        save("06b_list_cwd_variants.json", {"cwd": cwd, **cwd_vars})
        S["list_cwd_variants"] = {
            tag: [s.get("sessionId") for s in (((r.get("result") or {}).get("sessions") or []))]
            if isinstance(r, dict) else None for tag, r in cwd_vars.items()}

        # 5. second session, delete it, re-list, load deleted id
        new2 = try_request(acp, "session/new", {"cwd": cwd, "mcpServers": []})
        save("07_session_new_second.json", new2["response"])
        sid2 = (new2["response"].get("result") or {}).get("sessionId")
        print("[second session]", sid2)
        S["second_session"] = {"sessionId": sid2, "response": new2["response"]}
        if sid2:
            before, _ = do_list("07_session_list_before_delete.json", list_variants)
            del_rec = try_request(acp, "session/delete", {"sessionId": sid2})
            save("07_delete.json", del_rec)
            print("[delete] ->", json.dumps(del_rec["response"])[:400])
            after, _ = do_list("07_list_after_delete.json", list_variants)
            load_del = try_request(acp, "session/load",
                                   {"sessionId": sid2, "cwd": cwd, "mcpServers": []}, timeout=60)
            save("07_load_deleted.json", load_del["response"])
            print("[load deleted] ->", json.dumps(load_del["response"])[:400])
            S["delete"] = {"sessionId": sid2, "deleteResponse": del_rec["response"],
                           "beforeIds": [s.get("sessionId") for s in (((before.get("result") or {}).get("sessions") or []))] if isinstance(before, dict) else None,
                           "afterIds": [s.get("sessionId") for s in (((after.get("result") or {}).get("sessions") or []))] if isinstance(after, dict) else None,
                           "loadDeletedResponse": load_del["response"]}

        # 8. final list (title evidence for sid1 after prompt)
        fin, _ = do_list("08_final_list.json", list_variants)
        S["final_list"] = fin
        S["cwd"] = cwd
        S["sid1"] = sid
        S["initialCurrents"] = initial_currents
        S["permissions"] = acp.perm_answers
        save("09_summary.json", S)
        return 0
    finally:
        try:
            proc.terminate(); proc.wait(timeout=5)
        except Exception:
            proc.kill()
        err = proc.stderr.read().decode(errors="replace") if proc.stderr else ""
        print("--- stderr tail ---\n", err[-2000:])
        save("99_stderr.json", {"tail": err[-4000:]})


if __name__ == "__main__":
    sys.exit(main())
