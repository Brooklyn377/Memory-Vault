"""Applies server changes: writes the env file the llama-server unit reads, then restarts that server.
A change is applied now, or queued until the server has no call running."""
import json
import os
import subprocess
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

import agent
import serverflags
import settings

ENV = {"qwen": Path("/etc/memory-agent/llama-qwen.env"), "gpt": Path("/etc/memory-agent/llama-gpt.env"),
       "cur": Path("/etc/memory-agent/llama-cur.env"), "pa": Path("/etc/memory-agent/llama-pa.env")}
UNIT = {"qwen": "llama-server", "gpt": "memory-reviewer", "cur": "memory-curator-llm", "pa": "memory-assistant-llm"}
PORT = {"qwen": 8080, "gpt": 8081, "cur": 8082, "pa": 8083}
STATE = Path("/var/lib/memory-agent")
PENDING, LAST = STATE / "pending_apply.json", STATE / "last_apply.json"
KEYS = ("model_file", "context", "threads", "parallel")
WAKE = threading.Event()
_started = False


def _atomic(path, text):
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text)
    os.replace(tmp, path)


def write_env(model, s):
    _atomic(ENV[model], f"MODEL={s['model_file']}\nCTX={s['context']}\nTHREADS={s['threads']}\nPARALLEL={s['parallel']}\nEXTRA={serverflags.build(s)}\n")


def pending():
    try:
        return json.loads(PENDING.read_text())
    except (OSError, ValueError):
        return {}


def queue(model, vals):
    p = pending()
    p[model] = {"values": vals, "at": datetime.now().isoformat(timespec="seconds")}
    _atomic(PENDING, json.dumps(p))
    WAKE.set()


def cancel(model):
    p = pending()
    if p.pop(model, None) is not None:
        _atomic(PENDING, json.dumps(p))


def last():
    try:
        return json.loads(LAST.read_text())
    except (OSError, ValueError):
        return None


def health(model):
    try:
        import remote
        if remote.enabled(model):
            return remote.health(model)
    except Exception:
        pass
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{PORT[model]}/health", timeout=2) as r:
            return "ready" if r.status == 200 else "loading"
    except urllib.error.HTTPError:
        return "loading"
    except Exception:
        return "down"


def usable(model):
    """True if calls to this model can go ahead: its server answers now; or it is switched off (its calls wait until you
    load it or turn it on); or it is local and takes turns (a call waits for its turn and the model is loaded for it).
    The same test for all four models."""
    if health(model) == "ready":
        return True
    try:
        import remote
        if remote.enabled(model):
            return False
    except Exception:
        pass
    try:
        import power
        import turns
        return power.off(model) or turns.managed(model)
    except Exception:
        return False


def idle(model):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{PORT[model]}/slots", timeout=3) as r:
            return not any(x.get("is_processing") for x in json.load(r))
    except Exception:
        return True  # server not answering: nothing running to cut off


def busy(model):
    """True if the local server is working on a request now, False if it answered and has none, None if it could not be asked
    (the slots list is off, or the server is down): then nothing is concluded from it."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{PORT[model]}/slots", timeout=3) as r:
            return any(x.get("is_processing") for x in json.load(r))
    except Exception:
        return None


def _active(model):
    return subprocess.run(["systemctl", "is-active", "--quiet", UNIT[model]], timeout=10).returncode == 0


def _pid(model):
    r = subprocess.run(["systemctl", "show", "-p", "MainPID", "--value", UNIT[model]],
                       capture_output=True, text=True, timeout=10)
    return r.stdout.strip()


NICE = {"qwen": "Sweeper", "gpt": "Reviewer", "cur": "Curator", "pa": "Assistant", "hp": "Helper"}
FAILED = agent.STATE / "apply_failed.json"   # {model: what the card says} for the last Apply all that did not take


def failed(model=None):
    """What a model's card says about its last Apply all that did not take: the text, or "" (all of them without model)."""
    try:
        d = json.loads(FAILED.read_text())
    except (OSError, ValueError):
        d = {}
    return d if model is None else str(d.get(model) or "")


def set_failed(model, text):
    """text: shown in red on the model's card until an Apply all for it works ("" clears it)."""
    d = failed()
    if text:
        d[model] = text
    else:
        d.pop(model, None)
    _atomic(FAILED, json.dumps(d))


def apply_now(model, vals):
    """Save these settings and restart the model's server with them if it is running and has its turn, then wait until it
    is ready or has stopped, so the models of one Apply all load one after another. A model without its turn loads with
    them when its turn comes. Nothing is ever put back: loading may take long on old hardware. A server that stops while loading is caught by the turn manager
    (turns.py), which keeps the settings and shows on the card what llama-server said."""
    import turns
    turns.clear_start_failed(model)   # Apply all: a server that stopped while loading is tried again
    new = settings.load()
    before = dict(new[model])
    new[model].update(vals)
    now = datetime.now().isoformat(timespec="seconds")
    try:
        settings.save(new)
        write_env(model, new[model])
        restart = _active(model) and _has_turn(model)
        if restart:
            old = _pid(model)
            subprocess.run(["systemctl", "restart", "--no-block", UNIT[model]], check=True, timeout=30)
    except Exception as e:
        _atomic(LAST, json.dumps({"model": model, "at": now, "error": f"{type(e).__name__}: {str(e)[:100]}"}))
        set_failed(model, f"The last Apply all did not take: {type(e).__name__}: {str(e)[:150]}. Your new settings are kept.")
        raise
    _atomic(LAST, json.dumps({"model": model, "at": now, "before": {k: before[k] for k in KEYS},
                              "after": {k: new[model][k] for k in KEYS}}))
    set_failed(model, "")
    if not restart:
        if _active(model):
            agent.log(f"settings: saved the {NICE.get(model, model)}'s new settings; it does not have its turn now, so it "
                      f"loads with them when its turn comes")
        return
    agent.log(f"settings: restarted {UNIT[model]} with {new[model]['model_file']}, context {new[model]['context']}")
    _wait_up(model, old)   # the next model in this Apply all restarts only after this one is ready or has stopped


def _has_turn(model):
    """True if this model may load now: it has its turn, or it takes no turns (the manager is not running, or you
    loaded it by hand with its slider off)."""
    try:
        import power
        import turns
        return not turns.managed(model) or power.off(model) or model in turns.active()["group"]
    except Exception:
        return True


def _wait_up(model, old_pid):
    """Wait, with no time limit (old hardware can take long), until the restarted server is ready or has stopped."""
    while True:
        time.sleep(2)
        if not _active(model):
            return
        if _pid(model) not in ("", "0", old_pid) and health(model) == "ready":
            return


def _loop():
    while True:
        p = pending()
        if not p:
            WAKE.wait()   # sleeps until a change is queued
            WAKE.clear()
            continue
        for model, job in list(p.items()):
            if idle(model):
                try:
                    apply_now(model, job["values"])
                except Exception:
                    pass
                if pending().get(model) == job:
                    cancel(model)
        if pending():
            time.sleep(5)


def start():
    global _started
    if not _started:
        _started = True
        threading.Thread(target=_loop, daemon=True).start()
