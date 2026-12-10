#!/usr/bin/env python3
"""Model runner: lets the memory agent manage a llama-server on another machine (a GPU box, a PC).

It runs on that machine and owns its llama-server: starts it, restarts it with new settings from the agent's Settings
page, stops it, and reports its model files and options. Standard library only (Python 3.8+), on Linux, Windows and
macOS. Two ways to run llama-server:

  A container (Podman or Docker), e.g. the ghcr.io/ggml-org/llama.cpp server images. Adopt the one you already run:
      python3 model_runner.py --setup --adopt llama [--engine podman|docker]
  The runner reads that container's image, folders, port, GPU devices, security options, restart policy and command,
  and later recreates it with the same, replacing only the model, context, threads, slots and the flags you set on
  the card. Everything else in its command (for example --jinja and --api-key) is kept.

  A container that does not exist yet, which the runner creates when the first settings are applied:
      python3 model_runner.py --setup --create --engine podman --image IMAGE --models DIR [--device /dev/dri]

  If llama-server dies by itself, the runner starts it again (and waits longer after each quick death). Stopping it
  from the card keeps it stopped.

  A llama-server program on this machine:
      python3 model_runner.py --setup --llama /path/to/llama-server --models /path/to/models

Setup writes model_runner.json next to this file and prints a token once, for the Settings page. Then run
`python3 model_runner.py` (as a service, or in a terminal).

Safety: every request needs the token. Only model files inside the models folder can be used, numbers must be numbers,
and a flag is passed only if that llama-server's own --help lists it, with a plain value. Commands are run as lists,
never through a shell, and only the configured program or container engine with fixed subcommands. A change is kept
even if llama-server does not come up (nothing is put back); the reply then carries llama-server's last lines.

Updates: the agent asks for one with a commit and the sha256 it expects; the runner downloads model_runner.py from GitHub
at that commit (from REPO, or "repo" in model_runner.json, never from the request), installs it only if the sha256
matches and it is valid Python, and restarts."""
import argparse
import hashlib
import hmac
import json
import os
import re
import secrets
import signal
import subprocess
import sys
import threading
import time
import shutil
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PurePosixPath

HERE = Path(__file__).resolve().parent
CONFIG = HERE / "model_runner.json"
LOG = HERE / "model_runner-llama.log"
NAME = re.compile(r"[\w.\-]+\.gguf")
VALUE = re.compile(r"[\w.\-:/]{1,200}")
CNAME = re.compile(r"[\w][\w.\-]{0,127}")
# Options the card manages, with every spelling llama-server accepts: they are taken out of an adopted command
# before the card's values are added, so no option is given twice.
SAME = {"--model": ["-m"], "--ctx-size": ["-c"], "--threads": ["-t"], "--parallel": ["-np"],
        "--n-gpu-layers": ["-ngl", "--gpu-layers"], "--batch-size": ["-b"], "--ubatch-size": ["-ub"],
        "--flash-attn": ["-fa"], "--cache-type-k": ["-ctk"], "--cache-type-v": ["-ctv"], "--threads-batch": ["-tb"],
        "--model-draft": ["-md"], "--draft-max": ["--draft", "--draft-n"], "--draft-min": ["--draft-n-min"]}
MANAGED = ("--model", "--ctx-size", "--threads", "--parallel")

state = {"proc": None, "lock": threading.Lock(), "help": None, "dl": {}, "stop": set(), "applying": False}
HF = ("huggingface.co", "hf.co")
REPO = "Brooklyn377/Memory-Vault"   # where /update downloads this file from; "repo" in model_runner.json overrides it
SELF = Path(__file__).resolve()
RUNNING = hashlib.sha256(SELF.read_bytes()).hexdigest()   # the file this process runs: a later swap does not change it
STARTED = time.time()
CHUNK = 1024 * 1024


def load():
    return json.loads(CONFIG.read_text())


def save(c):
    tmp = CONFIG.with_suffix(".tmp")
    tmp.write_text(json.dumps(c, indent=1))
    os.replace(tmp, CONFIG)
    try:
        os.chmod(CONFIG, 0o600)
    except OSError:
        pass


def _run(cmd, timeout=120):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def _gpu_args(k):
    """The GPU part of a container's command: its devices, and the extra arguments a GPU needs (for example --gpus all)."""
    out = []
    for d in k.get("devices", []):
        out += ["--device", d]
    return out + list(k.get("run_args", []))


def flags_supported(c):
    if state["help"] is None:
        k = c.get("container")
        cmd = [k["engine"], "run", "--rm", *_gpu_args(k), k["image"], "--help"] if k else [c["llama"], "--help"]
        try:
            r = _run(cmd, 300)
            state["help"] = sorted(set(re.findall(r"--[a-z0-9][a-z0-9-]*", r.stdout + r.stderr)))
        except Exception:
            state["help"] = []
    return state["help"]


def models(c):
    root = Path(c["models"])
    return [{"name": p.name, "size": p.stat().st_size} for p in sorted(root.glob("*.gguf"))] if root.is_dir() else []


QUANT = re.compile(r"[-_.](?:UD-)?(?:I?Q\d\w*|F16|BF16|F32|MXFP4)(?:-\d{5}-of-\d{5})?$", re.I)


def _gguf_names(path):
    """The names inside a GGUF file ({"name": ..., "basename": ...}), from the first entries of its header; {} if unreadable."""
    import struct
    size, out = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4, 7: 1, 10: 8, 11: 8, 12: 8}, {}
    try:
        with open(path, "rb") as f:
            if f.read(4) != b"GGUF":
                return out
            f.read(12)   # version, tensor count

            def rd(fmt):
                return struct.unpack(fmt, f.read(struct.calcsize(fmt)))[0]

            def s():
                return f.read(rd("<Q")).decode("utf-8", "replace")

            def skip(t):
                if t == 8:
                    s()
                elif t == 9:
                    it, n = rd("<I"), rd("<Q")
                    for _ in range(n):
                        skip(it)
                else:
                    f.read(size[t])
            for _ in range(rd("<Q")):
                k, t = s(), rd("<I")
                if not k.startswith("general."):
                    break   # the general.* entries come first
                if t == 8 and k in ("general.name", "general.basename"):
                    out[k.split(".", 1)[1]] = s()
                else:
                    skip(t)
    except (OSError, struct.error, KeyError):
        pass
    return out


def find_mmproj(root, model):
    """The vision file (mmproj) of this model file, in the same folder, or None. A file with the model's name in its own name
    counts first; then one whose name inside the file is the model's. Several: F16, then BF16, then Q8_0."""
    root, norm = Path(root), (lambda x: re.sub(r"[^a-z0-9]", "", str(x).lower()))
    cands = [p for p in sorted(root.glob("*.gguf")) if "mmproj" in p.name.lower()]
    if not cands or not model:
        return None
    base = norm(QUANT.sub("", str(model)[:-5] if str(model).endswith(".gguf") else str(model)))
    hit = [p for p in cands if len(base) >= 6 and base in norm(p.name)]
    if not hit:
        mine = {norm(v) for v in _gguf_names(root / model).values() if len(norm(v)) >= 6}
        same = lambda a, b: a in b or b in a
        hit = [p for p in cands if any(same(a, norm(v)) for a in mine for v in _gguf_names(p).values() if len(norm(v)) >= 6)]
    rank = lambda p: (0 if "f16" in p.name.lower() and "bf16" not in p.name.lower() else 1 if "bf16" in p.name.lower() else 2 if "q8" in p.name.lower() else 3, p.name)
    return min(hit, key=rank).name if hit else None


def _spellings(flag):
    return [flag] + SAME.get(flag, [])


def _strip(args, flags):
    """args without any of these options (in any spelling) and their values."""
    drop = {s for f in flags for s in _spellings(f)}
    out, i = [], 0
    while i < len(args):
        a = args[i]
        if a in drop:
            i += 1
            if i < len(args) and (not args[i].startswith("-") or re.fullmatch(r"-\d+(\.\d+)?", args[i])):
                i += 1   # its value
            continue
        out.append(a)
        i += 1
    return out


SPLIT_NAME = re.compile(r"(.*)-(\d{5})-of-(\d{5})\.gguf")

def split_problem(name, names):
    """(The same check as gguf_info.split_problem in the agent.) For a model in several files (name-00001-of-00003.gguf): why it cannot be loaded as chosen, or "" if it can. Only part 1
    can be chosen (llama-server loads the rest itself), and every part must be in the models folder (names)."""
    m = SPLIT_NAME.fullmatch(str(name or ""))
    if not m:
        return ""
    base, k, n = m.group(1), int(m.group(2)), m.group(3)
    first = f"{base}-00001-of-{n}.gguf"
    if k != 1:
        return f"{name} is part {k} of a model in {int(n)} parts: pick part 1 ({first}); llama-server loads the rest itself."
    gone = [(i, f"{base}-{i:05d}-of-{n}.gguf") for i in range(2, int(n) + 1)]
    gone = [(i, g) for i, g in gone if g not in set(names)]
    if not gone:
        return ""
    if len(gone) == 1:
        what = f"part {gone[0][0]} ({gone[0][1]}) is"
    else:
        what = f"parts {', '.join(str(i) for i, _ in gone)} ({', '.join(g for _, g in gone)}) are"
    it = "it" if len(gone) == 1 else "them"
    return (f"{name} is part 1 of {int(n)}, but {what} not in the models folder. Download {it}, or wait until the download "
            "is done.")


def build(c, s):
    """Settings from the agent -> the llama-server arguments. Raises ValueError for anything not allowed."""
    root = Path(c["models"])
    k = c.get("container")
    model = str(s.get("model_file") or "")
    if not NAME.fullmatch(model) or not (root / model).is_file():
        raise ValueError(f"{model or 'no model'} is not a model file in {root}")
    problem = split_problem(model, [p.name for p in root.glob("*.gguf")])
    if problem:
        raise ValueError(problem)
    inside = (lambda f: str(PurePosixPath(k["models_in"]) / f)) if k else (lambda f: str(root / f))
    args = ["--model", inside(model)]
    for key, flag in (("context", "--ctx-size"), ("threads", "--threads"), ("parallel", "--parallel")):
        if s.get(key) not in (None, ""):
            args += [flag, str(int(float(s[key])))]
    sup = set(flags_supported(c))
    flags = dict(s.get("flags") or {})
    mm = find_mmproj(root, model) if flags.pop("--mmproj", None) == "auto" else None   # "auto": the vision file next to the model, if any
    for flag, v in flags.items():
        if not isinstance(flag, str) or not flag.startswith("--") or (sup and flag not in sup):
            raise ValueError(f"{flag} is not an option of this llama-server")
        if v is True:
            args.append(flag)
        elif v not in (None, False, ""):
            v = str(v)
            if v.endswith(".gguf"):
                if not NAME.fullmatch(v) or not (root / v).is_file():
                    raise ValueError(f"{v} is not a model file in {root}")
                v = inside(v)
            elif not VALUE.fullmatch(v):
                raise ValueError(f"{flag}: the value has odd characters")
            args += [flag, v]
    if mm:
        args += ["--mmproj", inside(mm)]
    own = list(MANAGED) + list(flags) + (["--mmproj"] if mm else [])
    if k:   # the adopted command, minus what the card sets, then the card's values
        return _strip(k["base_args"], own) + args
    return [c["llama"]] + _strip(c.get("base_args") or [], own) + args + ["--host", c.get("llama_host", "0.0.0.0"), "--port", str(c["llama_port"])]


# ---------- model files: download, list, delete (the Settings page's Servers card asks for these) ----------
def _hf(host):
    return host in HF or host.endswith(".huggingface.co")


def _download(c, st):
    root, name = Path(c["models"]), st["name"]
    part = root / (name + ".part")
    try:
        have = part.stat().st_size if part.exists() else 0
        req = urllib.request.Request(st["url"], headers={"Range": f"bytes={have}-"} if have else {})
        with urllib.request.urlopen(req, timeout=60) as r:
            if have and r.status != 206:
                have = 0
            total = have + int(r.headers.get("Content-Length") or 0)
            if shutil.disk_usage(root).free < total - have:
                raise OSError("not enough free disk space")
            st.update(status="running", done=have, total=total, error="")
            with open(part, "ab" if have else "wb") as f:
                while name not in state["stop"]:
                    buf = r.read(CHUNK)
                    if not buf:
                        break
                    f.write(buf)
                    st["done"] += len(buf)
        if name in state["stop"]:
            part.unlink(missing_ok=True)
            st["status"] = "cancelled"
        elif total and st["done"] < total:
            raise OSError("connection closed early")
        else:
            os.replace(part, root / name)
            st["status"] = "done"
    except Exception as e:
        st.update(status="failed", error=f"{type(e).__name__}: {str(e)[:120]}")
    finally:
        state["stop"].discard(name)


def start_download(c, url, confirmed):
    """Download a model file into the models folder. Hugging Face links start at once; any other host needs confirmed."""
    u = urllib.parse.urlparse(str(url).strip())
    if u.scheme != "https" or not u.hostname:
        raise ValueError("use a full https:// link")
    name = urllib.parse.unquote(Path(u.path).name)
    if not NAME.fullmatch(name):
        raise ValueError("the link must end in a .gguf file name")
    host = u.hostname.lower()
    if not _hf(host) and not confirmed:
        raise PermissionError(host)
    if (Path(c["models"]) / name).exists():
        raise ValueError(name + " already exists")
    old = state["dl"].get(name)
    if old and old["status"] in ("starting", "running"):
        raise ValueError("already downloading")
    path = u.path.replace("/blob/", "/resolve/", 1) if _hf(host) else u.path
    st = {"name": name, "url": urllib.parse.urlunparse(u._replace(path=path)), "host": host, "third_party": not _hf(host),
          "status": "starting", "done": 0, "total": 0, "error": ""}
    state["dl"][name] = st
    threading.Thread(target=_download, args=(c, st), daemon=True).start()


def downloads(c):
    out = [d for d in state["dl"].values() if d["status"] not in ("done", "cancelled")]   # a finished one is a model file now
    root = Path(c["models"])
    for p in sorted(root.glob("*.gguf.part")) if root.is_dir() else []:   # left by an earlier run
        if p.name[:-5] not in state["dl"]:
            out.append({"name": p.name[:-5], "status": "interrupted", "done": p.stat().st_size, "total": 0, "error": ""})
    return out


def delete_model(c, name, force):
    """Delete a model file. Refused while the running llama-server uses it, unless force."""
    root = Path(c["models"])
    if not NAME.fullmatch(name) or not (root / name).is_file():
        raise ValueError("no such model file")
    if not force and (c.get("settings") or {}).get("model_file") == name and running(c):
        raise ValueError(f"{name} is the model llama-server is running now")
    (root / name).unlink()


def health(c):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{c['llama_port']}/health", timeout=3) as r:
            return "ready" if r.status == 200 else "loading"
    except urllib.error.HTTPError as e:
        return "loading" if e.code == 503 else "down"
    except Exception:
        return "down"


# ---------- running it: a program this runner starts, or a container it recreates ----------
def running(c):
    k = c.get("container")
    if k:
        r = _run([k["engine"], "inspect", "--format", "{{.State.Running}}", k["name"]], 30)
        return r.returncode == 0 and r.stdout.strip() == "true"
    p = state["proc"]
    return bool(p and p.poll() is None)


def _stop(c):
    k = c.get("container")
    if k:
        _run([k["engine"], "rm", "--force", k["name"]], 120)
        return
    p = state["proc"]
    if p and p.poll() is None:
        p.terminate()
        try:
            p.wait(30)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait(10)
    state["proc"] = None


def _start(c, args):
    k = c.get("container")
    if k:
        cmd = [k["engine"], "run", "--detach", "--name", k["name"]]
        for v in k.get("binds", []):
            cmd += ["--volume", v]
        for p in k.get("ports", []):
            cmd += ["--publish", p]
        cmd += _gpu_args(k)
        for o in k.get("security_opt", []):
            cmd += ["--security-opt", o]
        for g in k.get("group_add", []):
            cmd += ["--group-add", g]
        if k.get("restart") and k["restart"] != "no":
            cmd += ["--restart", k["restart"]]
        r = _run(cmd + [k["image"]] + args, 600)
        with open(LOG, "a") as f:
            f.write(f"\n=== {time.ctime()} {' '.join(cmd + [k['image']] + _hide(args))}\n{r.stdout}{r.stderr}")
        if r.returncode:
            raise RuntimeError((r.stderr or r.stdout).strip()[-300:] or "the container did not start")
        return
    log = open(LOG, "ab")
    log.write(f"\n=== {time.ctime()} {' '.join(_hide(args))}\n".encode())
    state["proc"] = subprocess.Popen(args, stdout=log, stderr=subprocess.STDOUT)


def _hide(args):
    """For the log: the value after --api-key is not written down."""
    return [("[hidden]" if i and args[i - 1] in ("--api-key", "--api-key-file") else a) for i, a in enumerate(args)]


def _tail(c, n=12):
    k = c.get("container")
    if k:
        r = _run([k["engine"], "logs", "--tail", str(n), k["name"]], 30)
        lines = (r.stdout + r.stderr).splitlines()
        if lines:
            return lines[-n:]
    try:
        return LOG.read_text(errors="replace").splitlines()[-n:]
    except OSError:
        return []


def _wait_ready(c):
    """Wait, with no time limit (old hardware can take long to load a big model), until llama-server is ready (True) or
    stops (False)."""
    time.sleep(2)
    while True:
        if not running(c):
            return False
        if health(c) == "ready":
            return True
        time.sleep(2)


# ---------- the prompt cache in RAM: two thirds of the machine's memory limit ----------
CG = Path("/sys/fs/cgroup")
MIB = 1024 * 1024


def _limit():
    """This container's memory limit in bytes, or None: from its cgroup when it has a limit, else from /proc/meminfo (in
    a Proxmox LXC that shows the container's own limit)."""
    try:
        lim = (CG / "memory.max").read_text().strip()
        if lim.isdigit():
            return int(lim)
    except OSError:
        pass
    try:
        mi = {l.split(":")[0]: int(l.split()[1]) * 1024 for l in Path("/proc/meminfo").read_text().splitlines() if len(l.split()) >= 2}
        return mi["MemTotal"]
    except (OSError, ValueError, KeyError, IndexError):
        return None


def _cache_mib(note=True):
    """The prompt cache size: two thirds of the memory limit. The cache grows with every long prompt (a call that read
    files saves all of them) until it reaches this size, so the last third is left for llama-server itself and the file
    pages it and the runner use; with only 20% left the container locked up once the cache was full. Nothing is measured, so
    llama-server starts once. 0 (cache off) when the limit cannot be read."""
    lim = _limit()
    if lim is None:
        if note:
            _note("prompt cache in RAM: off (the memory limit could not be read)")
        return 0
    mib = lim * 2 // 3 // MIB
    if note:
        _note(f"prompt cache in RAM: {mib:,} MiB (two thirds of the memory limit of {lim // MIB:,} MiB)" if mib else
              "prompt cache in RAM: off (the memory limit is too small)")
    return int(mib)


# ---------- for the Stats page: this machine's memory, its graphics cards, and where llama-server put the model ----------
def ram():
    """{"limit", "used", "cache", "free"} in bytes for this container, or None. Used is what programs hold; the file
    cache (model files read from disk count here) can be freed by the kernel."""
    try:
        lim = (CG / "memory.max").read_text().strip()
        if lim.isdigit():
            cur = int((CG / "memory.current").read_text())
            stat = dict(l.split() for l in (CG / "memory.stat").read_text().splitlines() if len(l.split()) == 2)
            file = int(stat.get("file", 0))
            return {"limit": int(lim), "used": max(0, cur - file), "cache": file, "free": max(0, int(lim) - cur)}
    except (OSError, ValueError):
        pass
    try:
        mi = {l.split(":")[0]: int(l.split()[1]) * 1024 for l in Path("/proc/meminfo").read_text().splitlines() if len(l.split()) >= 2}
        cache = mi.get("Cached", 0) + mi.get("Buffers", 0)
        return {"limit": mi["MemTotal"], "used": max(0, mi["MemTotal"] - mi["MemFree"] - cache), "cache": cache, "free": mi["MemFree"]}
    except (OSError, ValueError, KeyError, IndexError):
        return None


def gpus():
    """The graphics cards this machine can use, with their memory in bytes: AMD from the driver's files (only the cards
    whose device is in this container's /dev/dri), NVIDIA from nvidia-smi. [] when none can be read."""
    out = []
    drm = Path("/sys/class/drm")
    for card in sorted(drm.glob("card[0-9]*")) if drm.is_dir() else []:
        dev = card / "device"
        if not re.fullmatch(r"card\d+", card.name) or not (dev / "mem_info_vram_total").exists():
            continue
        nodes = [card.name] + [p.name for p in (dev / "drm").glob("renderD*")] if (dev / "drm").is_dir() else [card.name]
        if not any((Path("/dev/dri") / n).exists() for n in nodes):
            continue   # a card of the host that was not passed into this container
        try:
            rd = lambda f: int((dev / f).read_text().strip())
            name = ""
            for f in ("product_name",):
                if (dev / f).exists():
                    name = (dev / f).read_text().strip()
            if not name:
                ue = dict(l.split("=", 1) for l in (dev / "uevent").read_text().splitlines() if "=" in l)
                name = f"AMD card {ue.get('PCI_SLOT_NAME', card.name)}"
            out.append({"name": name, "total": rd("mem_info_vram_total"), "used": rd("mem_info_vram_used"),
                        "gtt": rd("mem_info_gtt_used") if (dev / "mem_info_gtt_used").exists() else None})
        except (OSError, ValueError):
            continue
    if shutil.which("nvidia-smi"):
        r = _run(["nvidia-smi", "--query-gpu=name,memory.used,memory.total", "--format=csv,noheader,nounits"], 10)
        for line in r.stdout.splitlines() if r.returncode == 0 else []:
            p = [x.strip() for x in line.split(",")]
            if len(p) == 3 and p[1].isdigit() and p[2].isdigit():
                out.append({"name": p[0], "used": int(p[1]) * MIB, "total": int(p[2]) * MIB, "gtt": None})
    return out


def _launch(c, s, wait=False):
    """Start llama-server once with these settings and the prompt cache size. -> True if it is up (always True when not
    waiting)."""
    args = _strip(build(c, s), ["--cache-ram"])
    if "--cache-ram" in flags_supported(c):
        args += ["--cache-ram", str(_cache_mib())]
    _start(c, args)
    return _wait_ready(c) if wait else True


def _launch_bg(c, s):
    """_launch in the background (it waits for llama-server to load)."""
    def run():
        with state["lock"]:
            try:
                if not load().get("stopped"):
                    _launch(c, s)
            except (ValueError, RuntimeError) as e:
                _note(f"could not start llama-server: {e}")
    threading.Thread(target=run, daemon=True).start()


def apply(s):
    """Restart llama-server with these settings and keep them, whatever happens: nothing is ever put back. It waits with no
    time limit until llama-server is ready or stops. One that stops while loading is left stopped (the watchdog does not
    start it again) until the next Apply all or a start from its card, and the answer says what it said. Settings that
    cannot be used at all are refused before anything is stopped (build raises)."""
    c = load()
    build(c, s)
    with state["lock"]:
        _stop(c)
        c["settings"], c["stopped"] = s, False
        save(c)
        state["applying"] = True   # the watchdog leaves it alone while it loads
        try:
            _launch(c, s)
        except RuntimeError as e:
            state["applying"] = False
            c["stopped"] = True
            save(c)
            return {"ok": False, "error": f"llama-server stopped while loading {s.get('model_file')}", "log": _tail(c) + [str(e)]}
    try:   # outside the lock, so it can be stopped from its card while it loads
        ok = _wait_ready(c)
    finally:
        state["applying"] = False
    if ok or load().get("stopped") or load().get("settings") != s:   # ready; or stopped from its card, or applied again meanwhile
        return {"ok": True}
    with state["lock"]:
        c = load()
        c["stopped"] = True
        save(c)
    return {"ok": False, "error": f"llama-server stopped while loading {s.get('model_file')}", "log": _tail(c)}


def _note(text):
    try:
        with open(LOG, "a") as f:
            f.write(f"\n=== {time.ctime()} {text}\n")
    except OSError:
        pass


def watchdog(interval=15):
    """Start llama-server again when it died by itself (a crash, the machine ran out of memory), as long as you did not
    stop it from the card. Each quick death doubles the wait, up to 5 minutes, so a server that cannot run is not
    started in a tight loop."""
    wait, started = interval, 0.0
    while True:
        time.sleep(wait)
        try:
            c = load()
            if not c.get("settings") or c.get("stopped") or state["lock"].locked() or state["applying"] or running(c):
                if time.time() - started > 600:
                    wait = interval
                continue
            with state["lock"]:
                if running(load()) or load().get("stopped") or state["applying"]:
                    continue
                quick = time.time() - started < 120
                _stop(c)   # an exited container still holds its name
                _launch(c, c["settings"])
                started = time.time()
                _note("llama-server was not running; the runner started it again" + (" (it died again soon after the last start)" if quick else ""))
            wait = min(300, wait * 2) if quick else interval
        except Exception as e:
            _note(f"could not start llama-server again: {type(e).__name__}: {str(e)[:200]}")
            wait = min(300, wait * 2)


# ---------- updating itself: the agent asks, the file comes from GitHub ----------
def version(c):
    """What this runner runs: its file's sha256, the commit it came from (if an update put it here) and when it started."""
    u = c.get("update") or {}
    return {"sha256": RUNNING, "commit": u.get("commit", "") if u.get("sha256") == RUNNING else "", "started": STARTED}


def update(body):
    """Install model_runner.py from GitHub at the agent's commit, if it is the file the agent has, and restart. The request
    carries only the commit and the expected sha256: the file itself always comes from GitHub, from this runner's repo."""
    commit, want = str(body.get("commit", "")), str(body.get("sha256", ""))
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        return {"ok": False, "kind": "bad", "error": f'the commit must be 40 characters 0-9 and a-f; got "{commit[:60]}"'}
    if not re.fullmatch(r"[0-9a-f]{64}", want):
        return {"ok": False, "kind": "bad", "error": f'the sha256 must be 64 characters 0-9 and a-f; got "{want[:80]}"'}
    if want == RUNNING:
        return {"ok": True, "same": True}
    c = load()
    repo = str(c.get("repo") or REPO)
    if not re.fullmatch(r"[\w.\-]+/[\w.\-]+", repo):
        return {"ok": False, "kind": "bad", "error": f'"repo" in model_runner.json must be owner/name; got "{repo[:80]}"'}
    url = f"https://raw.githubusercontent.com/{repo}/{commit}/model_runner.py"
    try:
        with urllib.request.urlopen(url, timeout=60) as r:
            data = r.read(4 * CHUNK + 1)
        if len(data) > 4 * CHUNK:
            raise ValueError("the file is larger than 4 MB")
    except Exception as e:
        return {"ok": False, "kind": "download",
                "error": f"could not download model_runner.py from {url}: {type(e).__name__}: {str(e)[:150]}. Nothing was changed."}
    got = hashlib.sha256(data).hexdigest()
    if got != want:
        return {"ok": False, "kind": "mismatch",
                "error": f"the downloaded file does not match the agent's copy (expected sha256 {want}, got {got}), so it was not "
                         f"installed. This runner downloads from {repo}; check that the agent uses the same repository."}
    try:
        compile(data, str(SELF), "exec")
    except (SyntaxError, ValueError) as e:
        return {"ok": False, "kind": "python", "error": f"the downloaded file is not valid Python ({type(e).__name__}: {e}), so it was not installed."}
    tmp = SELF.with_name(SELF.name + ".new")
    tmp.write_bytes(data)
    os.chmod(tmp, SELF.stat().st_mode & 0o7777)
    os.replace(tmp, SELF)
    c["update"] = {"commit": commit, "sha256": got}
    save(c)
    msg = f"updated model_runner.py to commit {commit[:7]} from GitHub; restarting"
    _note(msg)
    print(msg, flush=True)
    threading.Thread(target=_restart, daemon=True).start()
    return {"ok": True}


def _restart():
    """Run the new file in this same process (as a service or in a terminal alike). A llama-server program it started is
    stopped first so the new runner can start it again on its port; a container keeps running."""
    time.sleep(1)   # the reply to /update goes out first
    while llama["busy"]:   # a llama.cpp update finishes first
        time.sleep(2)
    with state["lock"]:
        c = load()
        if not c.get("container"):
            _stop(c)
        os.execv(sys.executable, [sys.executable, str(SELF)] + sys.argv[1:])


# ---------- llama.cpp itself: which build runs here, and switching to another build from GitHub ----------
# The agent sends only a build name (b13132). A program runner downloads llama.cpp's own archive for this system,
# processor and backend from GitHub, checks it against the sha256 GitHub lists for it, unpacks it into its own folder
# (BUILDS/<build>, your own files are never touched) and points the settings at it. A container runner switches to that
# build's llama.cpp image. The one before is kept for Put back.
GH = "https://api.github.com/repos/ggml-org/llama.cpp/releases"
GHCR = "ghcr.io/ggml-org/llama.cpp"
BUILDS = HERE / "llama.cpp"
BUILD = re.compile(r"b\d+")
IMAGE = re.compile(r"(?:ghcr\.io/)?ggml-org/llama\.cpp:server(?:-(?!b\d)([a-z][a-z0-9]*))?(?:-(b\d+|v\d+(?:\.\d+)+))?")
GPU_LIB = re.compile(r"(?:lib)?ggml-(vulkan|cuda|hip|sycl|metal|opencl|musa|openvino|cann)\.(?:so|dll|dylib)")
NICE_BK = {"vulkan": "Vulkan", "cuda": "CUDA", "rocm": "ROCm", "sycl": "SYCL", "metal": "Metal", "cpu": "CPU", "opencl": "OpenCL",
           "musa": "MUSA", "openvino": "OpenVINO", "cann": "CANN", "intel": "SYCL"}
FLAVOR_BK = {"": "cpu", "cuda12": "cuda", "cuda13": "cuda", "intel": "sycl"}   # image flavor -> backend, when not the same word
llama = {"busy": False, "step": "", "result": None, "info": {}, "check": {}}


def _num(tag):
    return int(re.sub(r"\D", "", tag) or 0)


def _build_of(text):
    """The build number from llama-server --version: "version: 1.1.1 (build 13075, commit abc1234)", or the older
    "version: 13075 (abc1234)". -> "b13075", or ""."""
    m = re.search(r"\(build (\d+)", text) or re.search(r"version: (\d+) \(", text)
    return f"b{m.group(1)}" if m else ""


def _system():
    """(GitHub's word for this system, for this processor), or a plain reason why llama.cpp has no archives for it."""
    import platform
    osn = "ubuntu" if sys.platform.startswith("linux") else "win" if sys.platform == "win32" else "macos" if sys.platform == "darwin" else ""
    mach = platform.machine().lower()
    arch = "x64" if mach in ("x86_64", "amd64") else "arm64" if mach in ("aarch64", "arm64") else ""
    return osn, arch, sys.platform, mach


def _ask_program(path):
    """What a llama-server program is: its build and its backend. Raises ValueError with what went wrong."""
    try:
        v = _run([path, "--version"], 60)
        d = _run([path, "--list-devices"], 120)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise ValueError(f"{type(e).__name__}: {str(e)[:150]}")
    build = _build_of(v.stdout + v.stderr)
    if not build:
        raise ValueError(f"llama-server --version said: {(v.stdout + v.stderr).strip()[:200] or 'nothing'}")
    if sys.platform == "darwin":
        return build, "metal"   # GitHub's macOS archives have one build per processor, with Metal
    found = set()
    try:
        for f in Path(path).resolve().parent.iterdir():
            m = GPU_LIB.fullmatch(f.name)
            if m:
                found.add(m.group(1))
    except OSError:
        pass
    if not found:   # a build with its backends inside the program: the devices it lists say which
        if "Available devices" not in d.stdout:
            raise ValueError(f"llama-server --list-devices said: {(d.stdout + d.stderr).strip()[-200:] or 'nothing'}")
        for line in d.stdout.splitlines():
            m = re.match(r"\s+([A-Za-z]+)\d*:", line)
            if m:
                found.add(m.group(1).lower())
    found = {{"hip": "rocm", "mtl": "metal"}.get(b, b) for b in found}
    if len(found) > 1:
        raise ValueError(f"it has more than one GPU backend ({', '.join(sorted(NICE_BK.get(b, b) for b in found))}), so which build to take is not clear")
    return build, (found.pop() if found else "cpu")


def llama_info(c):
    """What runs here: {"kind", "build", "backend", "image"/"path", "error"}. Asked once per program or image."""
    k = c.get("container")
    key = ("image", k["image"]) if k else ("path", c.get("llama", ""))
    if llama["info"].get("key") == key and not (llama["info"]["error"] and time.time() - llama["info"]["at"] > 300):
        return llama["info"]
    info = {"key": key, "kind": "container" if k else "program", "build": "", "backend": "", "error": "", "at": time.time()}
    try:
        if k:
            m = IMAGE.fullmatch(k["image"])
            if not m:
                raise ValueError(f"This container's image is {k['image']}, not one of llama.cpp's own images ({GHCR}), so it cannot be updated from here.")
            flavor = m.group(1) or ""
            info.update(flavor=flavor, backend=FLAVOR_BK.get(flavor, flavor))
            if m.group(2) and BUILD.fullmatch(m.group(2)):
                info["build"] = m.group(2)
            else:   # a tag that moves (server-vulkan) or a release: the image itself says which build it holds
                r = _run([k["engine"], "run", "--rm", k["image"], "--version"], 300)
                info["build"] = _build_of(r.stdout + r.stderr)
                if not info["build"]:
                    raise ValueError(f"Could not ask llama-server what it runs on: {(r.stdout + r.stderr).strip()[-200:] or 'it said nothing'}.")
        else:
            info["build"], info["backend"] = _ask_program(c["llama"])
    except ValueError as e:
        info["error"] = str(e) if str(e).startswith(("This container", "Could not")) else f"Could not ask llama-server what it runs on: {e}."
    except (OSError, subprocess.TimeoutExpired) as e:
        info["error"] = f"Could not ask llama-server what it runs on: {type(e).__name__}: {str(e)[:150]}."
    llama["info"] = info
    return info


def _gh(path, timeout=30):
    req = urllib.request.Request(GH + path, headers={"Accept": "application/vnd.github+json", "User-Agent": "memory-agent-runner"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def _cuda_driver():
    """The newest CUDA version this machine's NVIDIA driver supports, (13, 0), or None."""
    if not shutil.which("nvidia-smi"):
        return None
    r = _run(["nvidia-smi"], 30)
    m = re.search(r"CUDA Version:\s*(\d+)\.(\d+)", r.stdout)
    return (int(m.group(1)), int(m.group(2))) if m else None


def _ver(s):
    return tuple(int(x) for x in s.split("."))


def _pick(assets, tag, info):
    """The archive (and the CUDA runtime archive that goes with a CUDA build) for this machine among a build's GitHub
    files. -> [asset, ...]. Raises ValueError with the reason when there is none, or more than one that could fit."""
    osn, arch, plat, mach = _system()
    bk = info["backend"]
    where = f"{plat}, {mach}, {NICE_BK.get(bk, bk)}"
    names = {a.get("name"): a for a in assets if isinstance(a, dict)}
    if not osn or not arch:
        raise ValueError(f"GitHub has no llama.cpp archive for this system, so this machine ({where}) cannot take llama.cpp {tag}. Nothing was changed.")
    ext = r"zip" if osn == "win" else r"tar\.gz"
    if osn == "macos":
        pat = rf"llama-{tag}-bin-macos-{arch}\.tar\.gz"
    elif bk == "cpu":
        pat = rf"llama-{tag}-bin-ubuntu-{arch}\.tar\.gz" if osn == "ubuntu" else rf"llama-{tag}-bin-win-cpu-{arch}\.zip"
    else:
        pat = rf"llama-{tag}-bin-{osn}-{bk}(?:-(\d+(?:\.\d+)*))?-{arch}\.{ext}"
    hits = [(n, re.fullmatch(pat, n)) for n in names]
    hits = [(n, m) for n, m in hits if m]
    want = f"llama-{tag}-bin-{osn}-{'' if bk == 'cpu' or osn == 'macos' else bk + '-'}{arch} archive"
    if bk == "cuda" and hits:
        drv = _cuda_driver()
        if drv is None:
            raise ValueError(f"nvidia-smi did not say which CUDA version this machine's driver supports, so which of GitHub's CUDA builds of "
                             f"llama.cpp {tag} fits is not clear. Nothing was changed.")
        fit = [(n, m) for n, m in hits if m.group(1) and _ver(m.group(1)) <= drv]
        if not fit:
            raise ValueError(f"GitHub has no {want} for CUDA {drv[0]}.{drv[1]} or older (what this machine's driver supports) for llama.cpp "
                             f"{tag}, so this machine ({where}) cannot take it. Nothing was changed.")
        n, m = max(fit, key=lambda x: _ver(x[1].group(1)))
        rt = [x for x in names if re.fullmatch(rf"cudart-llama-(?:{tag}-)?bin-{osn}-cuda-{re.escape(m.group(1))}-{arch}\.{ext}", x)]
        return [names[n]] + [names[x] for x in rt[:1]]
    if not hits:
        raise ValueError(f"GitHub has no {want} for llama.cpp {tag}, so this machine ({where}) cannot take it. Nothing was changed.")
    if len(hits) > 1:
        raise ValueError(f"GitHub has several archives that could fit this machine for llama.cpp {tag} "
                         f"({', '.join(sorted(n for n, _ in hits))}), and which one is right is not clear. Nothing was changed.")
    return [names[hits[0][0]]]


def _ghcr(tag, head=False):
    """llama.cpp's image repository: the manifest of this tag (server-vulkan-b13119), or with head only whether it is
    there. A tag that is not there: None (head: False)."""
    with urllib.request.urlopen("https://ghcr.io/token?scope=repository:ggml-org/llama.cpp:pull", timeout=30) as r:
        tok = json.load(r)["token"]
    req = urllib.request.Request(f"https://ghcr.io/v2/ggml-org/llama.cpp/manifests/{tag}", method="HEAD" if head else "GET", headers={
        "Authorization": "Bearer " + tok, "Accept": "application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution."
        "manifest.list.v2+json, application/vnd.docker.distribution.manifest.v2+json, application/vnd.oci.image.manifest.v1+json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return True if head else json.loads(r.read(4 * MIB))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return False if head else None
        raise


def _newest_image(info):
    """The build of llama.cpp's newest image for this backend: its moving tag (server-vulkan) says which build it is
    (org.opencontainers.image.version), and that build's own tag must be there. -> "b13119". Raises ValueError."""
    moving = _image(info, "x").split(":", 1)[1][:-2]
    m = _ghcr(moving)
    if m is None:
        raise ValueError(f"llama.cpp has no {moving} image")
    tag = str((m.get("annotations") or {}).get("org.opencontainers.image.version") or "")
    if not BUILD.fullmatch(tag):
        raise ValueError(f"the {moving} image does not say which build it is")
    if not _ghcr(_image(info, tag).split(":", 1)[1], head=True):
        raise ValueError(f"the {moving} image is build {tag}, but there is no {_image(info, tag).split(':', 1)[1]} image")
    return tag


def _image(info, tag):
    return f"{GHCR}:server{'-' + info['flavor'] if info.get('flavor') else ''}-{tag}"


def llama_check(c, force=False):
    """Find the newest llama.cpp build this machine can take: one with an archive for it (a program), or the newest
    image for its backend (a container; images are not made for every build, and not for the same ones as the archives). At most every 10 minutes when
    asked, else every 6 hours. A failed check keeps what the last good one found."""
    ch = llama["check"]
    if time.time() - ch.get("at", 0) < (600 if force else 6 * 3600) or ch.get("running"):
        return
    ch["running"] = True
    try:
        info = llama_info(c)
        if info["error"]:
            raise ValueError(info["error"])
        found = ""
        if info["kind"] == "container":
            found = _newest_image(info)
        else:
            for rel in [r for r in _gh("?per_page=30") if BUILD.fullmatch(str(r.get("tag_name") or ""))]:
                try:
                    _pick(rel.get("assets") or [], rel["tag_name"], info)
                    found = rel["tag_name"]
                    break
                except ValueError:
                    continue
        ch.update(newest=found, error="" if found else "none of llama.cpp's last 30 builds has one for this machine")
    except Exception as e:
        ch["error"] = f"{type(e).__name__}: {str(e)[:150]}"
    finally:
        ch.update(at=time.time(), running=False)


def llama_status(c):
    info = llama_info(c)
    if time.time() - llama["check"].get("at", 0) > 6 * 3600 and not llama["check"].get("running"):
        threading.Thread(target=llama_check, args=(c,), daemon=True).start()
    ch, k = llama["check"], c.get("container") or {}
    newest = ch.get("newest", "")
    prev = k.get("image_prev") if k else c.get("llama_prev")
    return {"kind": info["kind"], "build": info["build"], "backend": NICE_BK.get(info["backend"], info["backend"]), "error": info["error"],
            "newest": newest, "newest_error": ch.get("error", ""), "checked": ch.get("at", 0),
            "available": bool(newest and not info["error"] and (not info["build"] or _num(newest) > _num(info["build"]))),
            "previous": (c.get("llama_prev_build") or "an earlier build") if prev else "",
            "busy": llama["busy"], "step": llama["step"], "result": llama["result"]}


def _get(url, dest, want, size):
    """Download url to dest and check its sha256 against GitHub's ("sha256:..."). Raises ValueError."""
    if shutil.disk_usage(dest.parent).free < size * 4:   # the archive and what it unpacks to
        raise ValueError(f"not enough free disk space for {dest.name} ({size // MIB:,} MiB, about four times that with it unpacked)")
    h = hashlib.sha256()
    with urllib.request.urlopen(url, timeout=60) as r, open(dest, "wb") as f:
        while True:
            buf = r.read(CHUNK)
            if not buf:
                break
            h.update(buf)
            f.write(buf)
    if not want.startswith("sha256:"):
        raise ValueError(f"GitHub lists no checksum for {dest.name}, so it cannot be checked. Nothing was changed.")
    if h.hexdigest() != want.split(":", 1)[1]:
        raise ValueError(f"The download of {dest.name} does not match the checksum GitHub lists for it. Nothing was changed.")


def _inside(root, name):
    p = os.path.normpath(os.path.join(str(root), name))
    if os.path.isabs(name) or not (p == str(root) or p.startswith(str(root) + os.sep)):
        raise ValueError(f"the archive holds {name}, which would land outside its folder. Nothing was changed.")


def _unpack(arc, dest):
    import tarfile
    import zipfile
    dest.mkdir(parents=True, exist_ok=True)
    if arc.name.endswith(".zip"):
        with zipfile.ZipFile(arc) as z:
            for n in z.namelist():
                _inside(dest, n)
            z.extractall(dest)
        return
    with tarfile.open(arc, "r:gz") as t:
        ms = t.getmembers()
        for m in ms:
            _inside(dest, m.name)
            if m.issym():
                _inside(dest, os.path.join(os.path.dirname(m.name), m.linkname))
            elif m.islnk():
                _inside(dest, m.linkname)
            elif not (m.isfile() or m.isdir()):
                raise ValueError(f"the archive holds {m.name}, which is not a file, folder or link. Nothing was changed.")
        if hasattr(tarfile, "tar_filter"):
            t.extractall(dest, members=ms, filter="tar")
        else:
            t.extractall(dest, members=ms)


def _fetch(tag, info):
    """Download, check and unpack this build into BUILDS/<tag>. -> the new llama-server's path. Raises ValueError."""
    rel = _gh("/tags/" + tag)
    picks = _pick(rel.get("assets") or [], tag, info)
    BUILDS.mkdir(exist_ok=True)
    part = BUILDS / (tag + ".part")
    shutil.rmtree(part, ignore_errors=True)
    part.mkdir()
    try:
        for a in picks:
            arc = part / a["name"]
            llama["step"] = f"downloading {a['name']}"
            _get(a["browser_download_url"], arc, str(a.get("digest") or ""), int(a.get("size") or 0))
            llama["step"] = f"unpacking {a['name']}"
            _unpack(arc, part / ("rt" if a["name"].startswith("cudart") else "main"))
            arc.unlink()
        exe = "llama-server.exe" if sys.platform == "win32" else "llama-server"
        found = [p for p in (part / "main").rglob(exe) if p.is_file()]
        if len(found) != 1:
            raise ValueError(f"the archive holds {len(found)} {exe} programs, not one. Nothing was changed.")
        rt = part / "rt"
        if rt.is_dir():   # the CUDA runtime goes next to llama-server
            for f in rt.rglob("*"):
                if (f.is_file() or f.is_symlink()) and not (found[0].parent / f.name).exists():
                    os.replace(f, found[0].parent / f.name)
            shutil.rmtree(rt)
        if sys.platform != "win32":
            os.chmod(found[0], found[0].stat().st_mode | 0o755)
        llama["step"] = "checking that it runs here"
        try:
            r = _run([str(found[0]), "--version"], 60)
            ok = r.returncode == 0 and _build_of(r.stdout + r.stderr)
            said = (r.stdout + r.stderr).strip().splitlines()[-3:]
        except (OSError, subprocess.TimeoutExpired) as e:
            ok, said = False, [f"{type(e).__name__}: {e}"]
        if not ok:
            raise ValueError(f"The new llama-server does not run on this machine: {' | '.join(said)[-300:] or 'it said nothing'}. Nothing was changed.")
        final = BUILDS / tag
        if final.exists():
            shutil.rmtree(final)
        os.replace(part, final)
        return final / found[0].relative_to(part)
    except Exception:
        shutil.rmtree(part, ignore_errors=True)
        raise


def _pull(tag, info, k):
    """Pull this build's llama.cpp image and check that it runs. -> the image name. Raises ValueError."""
    img = _image(info, tag)
    llama["step"] = f"pulling {img}"
    r = _run([k["engine"], "pull", img], 3600)
    if r.returncode:
        raise ValueError(f"{k['engine']} pull {img} failed: {(r.stderr or r.stdout).strip()[-250:]}. Nothing was changed.")
    llama["step"] = "checking that it runs here"
    r = _run([k["engine"], "run", "--rm", img, "--version"], 300)
    if r.returncode or not _build_of(r.stdout + r.stderr):
        said = " | ".join((r.stdout + r.stderr).strip().splitlines()[-3:])
        raise ValueError(f"The new llama-server does not run on this machine: {said[-300:] or 'it said nothing'}. Nothing was changed.")
    return img


def _switch(new, new_build):
    """Use the new program or image (the one in use is kept for Put back), and restart llama-server with it if it ran.
    -> the result for the agent."""
    with state["lock"]:
        c = load()
        k = c.get("container")
        old_build = llama_info(c)["build"]
        if k:
            k["image_prev"], k["image"] = k["image"], new
        else:
            c["llama_prev"], c["llama"] = c.get("llama"), str(new)
        c["llama_prev_build"] = old_build
        was = bool(c.get("settings")) and not c.get("stopped") and running(c)
        res = {"build": new_build, "previous": old_build or "an earlier build", "loaded": False, "ok": True}
        if was:
            llama["step"] = f"restarting llama-server with {new_build}"
            _stop(c)
        save(c)
        state["help"] = None   # its options may differ
        llama["info"] = {}
        if not was:
            return res
        state["applying"] = True
        try:
            _launch(c, c["settings"])
        except RuntimeError as e:
            state["applying"] = False
            c["stopped"] = True
            save(c)
            return dict(res, ok=False, model=c["settings"].get("model_file"), log=_tail(c) + [str(e)])
    llama["step"] = f"loading {c['settings'].get('model_file')}"
    try:
        ok = _wait_ready(c)
    finally:
        state["applying"] = False
    if ok or load().get("stopped"):
        return dict(res, loaded=ok)
    with state["lock"]:
        c = load()
        c["stopped"] = True
        save(c)
    return dict(res, ok=False, model=c["settings"].get("model_file"), log=_tail(c))


def _llama_job(what, tag=""):
    try:
        c = load()
        if what == "update":
            info = llama_info(c)
            if info["error"]:
                raise ValueError(info["error"] + " Nothing was changed.")
            new = _pull(tag, info, c["container"]) if c.get("container") else _fetch(tag, info)
            res = _switch(new, tag)
        else:
            res = _switch(c["container"]["image_prev"] if c.get("container") else c["llama_prev"], c.get("llama_prev_build") or "an earlier build")
        res["what"] = what
    except Exception as e:   # before the switch (_switch itself does not raise them): nothing was changed
        why = str(e) if isinstance(e, ValueError) else f"{type(e).__name__}: {str(e)[:200]}"
        res = {"ok": False, "what": what, "build": tag, "error": why if why.endswith("Nothing was changed.") else why.rstrip(".") + ". Nothing was changed."}
    res["id"] = time.time()
    _note(f"llama.cpp {what}: " + (res.get("error") or f"{res['build']} is in use" + ("" if res["ok"] else f"; llama-server stopped while loading {res.get('model')}")))
    llama.update(result=res, busy=False, step="")


def llama_start(what, tag=""):
    """Start an update to this build, or Put back, in the background. Raises ValueError for a request that is refused."""
    c = load()
    if what == "update":
        if not BUILD.fullmatch(tag):
            raise ValueError(f'that is not a llama.cpp build name (like b13132): "{tag[:40]}"')
        if llama_info(c)["build"] == tag:
            raise ValueError(f"llama.cpp {tag} is already in use on this machine. Nothing was changed.")
    elif not ((c.get("container") or {}).get("image_prev") if c.get("container") else c.get("llama_prev")):
        raise ValueError("No previous llama.cpp is kept on this machine.")
    with state["lock"]:
        if llama["busy"]:
            raise ValueError("An update is already running on this machine.")
        llama.update(busy=True, step="starting")
    threading.Thread(target=_llama_job, args=(what, tag), daemon=True).start()


def status():
    c = load()
    return {"version": version(c), "running": running(c), "health": health(c), "settings": c.get("settings"), "stopped": bool(c.get("stopped")),
            "models": models(c), "flags": flags_supported(c), "llama_port": c["llama_port"],
            "container": (c.get("container") or {}).get("name"), "log": _tail(c, 6), "downloads": downloads(c),
            "ram": ram(), "gpus": gpus(), "cache_mib": _cache_mib(note=False) if "--cache-ram" in flags_supported(c) else None,
            "llama": llama_status(c)}


class H(BaseHTTPRequestHandler):
    def _auth(self):
        got = self.headers.get("Authorization", "")
        return hmac.compare_digest(got.encode(), ("Bearer " + load()["token"]).encode())

    def _send(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if not self._auth():
            return self._send(401, {"error": "token"})
        if self.path == "/status":
            return self._send(200, status())
        self._send(404, {"error": "not found"})

    def do_POST(self):
        if not self._auth():
            return self._send(401, {"error": "token"})
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
            if self.path == "/apply":
                return self._send(200, apply(body))
            if self.path == "/update":
                return self._send(200, update(body))
            if self.path == "/llama/check":   # waits for the check (at most every 10 minutes)
                llama_check(load(), force=True)
                return self._send(200, {"ok": True})
            if self.path == "/llama/update":
                llama_start("update", str(body.get("tag", "")))
                return self._send(200, {"ok": True})
            if self.path == "/llama/previous":
                llama_start("previous")
                return self._send(200, {"ok": True})
            c = load()
            if self.path == "/download":
                try:
                    start_download(c, body.get("url", ""), bool(body.get("confirmed")))
                except PermissionError as e:
                    return self._send(409, {"error": f"third_party:{e}"})
                return self._send(200, {"ok": True})
            if self.path == "/download/cancel":
                name = str(body.get("name", ""))
                if not NAME.fullmatch(name):
                    raise ValueError("bad name")
                if name in state["dl"] and state["dl"][name]["status"] in ("starting", "running"):
                    state["stop"].add(name)
                else:
                    (Path(c["models"]) / (name + ".part")).unlink(missing_ok=True)
                    state["dl"].pop(name, None)
                return self._send(200, {"ok": True})
            if self.path == "/models/delete":
                delete_model(c, str(body.get("name", "")), bool(body.get("force")))
                return self._send(200, {"ok": True})
            if self.path == "/stop":
                with state["lock"]:
                    _stop(c)
                    c["stopped"] = True
                    save(c)
                return self._send(200, {"ok": True})
            if self.path == "/start":
                if not c.get("settings"):
                    raise ValueError("nothing to start yet: pick a model under Model on that server on a card, and press Apply all")
                build(c, c["settings"])   # settings that cannot be used are refused here, not later in the background
                with state["lock"]:
                    c["stopped"] = False
                    save(c)
                    if not running(c):
                        _launch_bg(c, c["settings"])
                return self._send(200, {"ok": True})
        except (ValueError, TypeError, RuntimeError) as e:
            return self._send(400, {"error": str(e)})
        self._send(404, {"error": "not found"})

    def log_message(self, *a):
        pass


# ---------- setup ----------
def _flag_value(args, flag):
    for i, a in enumerate(args[:-1]):
        if a in _spellings(flag):
            return args[i + 1]
    return None


def adopt(engine, name):
    """Read an existing llama-server container. -> (container settings, models folder here, llama port, settings)."""
    if not CNAME.fullmatch(name):
        raise SystemExit("that container name has odd characters")
    r = _run([engine, "inspect", name], 60)
    if r.returncode:
        raise SystemExit(f"{engine} inspect {name} failed: {(r.stderr or r.stdout).strip()[:300]}")
    info = json.loads(r.stdout)[0]
    cfg, host = info.get("Config") or {}, info.get("HostConfig") or {}
    args = list(cfg.get("Cmd") or [])
    model = _flag_value(args, "--model")
    if not model:
        raise SystemExit("its command has no -m (model file), so the models folder cannot be found")
    models_in = str(PurePosixPath(model).parent)
    binds = list(host.get("Binds") or [])
    folder = next((b.split(":")[0] for b in binds if b.split(":")[1:2] == [models_in]), None)
    if not folder:
        raise SystemExit(f"no folder of this machine is mounted at {models_in} in that container")
    ports = []
    for cport, hs in (host.get("PortBindings") or {}).items():
        for hb in hs or []:
            ip = hb.get("HostIp") or ""
            ports.append(f"{ip + ':' if ip else ''}{hb.get('HostPort')}:{cport.split('/')[0]}")
    devices = [d.get("PathOnHost") + ":" + d.get("PathInContainer") for d in host.get("Devices") or [] if d.get("PathOnHost")]
    lport = _flag_value(args, "--port") or "8080"
    hport = next((p.split(":")[-2] for p in ports if p.endswith(":" + lport)), lport)
    k = {"engine": engine, "name": name, "image": cfg.get("Image") or info.get("ImageName"), "binds": binds,
         "ports": ports, "devices": devices, "security_opt": list(host.get("SecurityOpt") or []),
         "group_add": list(host.get("GroupAdd") or []), "restart": (host.get("RestartPolicy") or {}).get("Name") or "no",
         "models_in": models_in, "base_args": args}
    settings = {"model_file": PurePosixPath(model).name, "context": _flag_value(args, "--ctx-size"),
                "threads": _flag_value(args, "--threads"), "parallel": _flag_value(args, "--parallel"), "flags": {}}
    return k, folder, int(hport), {x: v for x, v in settings.items() if v is not None}


def main():
    ap = argparse.ArgumentParser(description="Let the memory agent manage this machine's llama-server.")
    ap.add_argument("--setup", action="store_true", help="write the settings file and print a new token")
    ap.add_argument("--adopt", metavar="CONTAINER", help="manage this existing llama-server container")
    ap.add_argument("--engine", default="podman", choices=["podman", "docker"], help="container engine (default podman)")
    ap.add_argument("--device", action="append", default=[], metavar="HOST[:CONTAINER]",
                    help="a device the container needs, e.g. --device /dev/dri for a GPU (Vulkan) or /dev/kfd for ROCm; "
                         "repeat for more. Needed when the engine does not report the device, as Podman does not for "
                         "Quadlet's AddDevice")
    ap.add_argument("--create", action="store_true", help="with --setup: manage a llama-server container that does not exist yet; "
                    "the runner creates it when the first settings are applied (needs --image and --models)")
    ap.add_argument("--image", help="with --create: the llama.cpp server image, e.g. ghcr.io/ggml-org/llama.cpp:server-vulkan")
    ap.add_argument("--name", default="llama-server", help="with --create: the container's name (default llama-server)")
    ap.add_argument("--group-add", action="append", default=[], metavar="GROUP",
                    help="with --create: a group the container joins (the GPU device's group id, or keep-groups with rootless Podman)")
    ap.add_argument("--security-opt", action="append", default=[], metavar="OPT", help="with --create: another --security-opt for the container (ROCm wants seccomp=unconfined)")
    ap.add_argument("--run-arg", action="append", default=[], metavar="ARG", help="with --create: another argument for the container engine's run, written --run-arg=--gpus --run-arg=all (Docker with an NVIDIA GPU)")
    ap.add_argument("--base-arg", action="append", default=[], metavar="ARG", help="with --create or --llama: another argument for llama-server itself, written --base-arg=--n-gpu-layers --base-arg=999")
    ap.add_argument("--api-key", help="with --create or --llama: the key llama-server asks for (not shown in the runner's log)")
    ap.add_argument("--jinja", action="store_true", help="with --llama: always start llama-server with --jinja (a container made by --create has it)")
    ap.add_argument("--llama", help="path to llama-server (without a container)")
    ap.add_argument("--models", help="folder with the .gguf model files (without a container)")
    ap.add_argument("--listen", default="0.0.0.0", help="address the runner listens on (default 0.0.0.0)")
    ap.add_argument("--port", type=int, default=8090, help="the runner's port (default 8090)")
    ap.add_argument("--llama-port", type=int, default=8080, help="llama-server's port, without a container (default 8080)")
    a = ap.parse_args()
    if a.setup:
        old = load() if CONFIG.exists() else {}
        if a.adopt:
            k, folder, lport, settings = adopt(a.engine, a.adopt)
            for dev in a.device:   # devices the engine did not report
                dev = dev if ":" in dev else f"{dev}:{dev}"
                if dev not in k["devices"]:
                    k["devices"].append(dev)
            c = dict(old, container=k, models=folder, llama_port=lport, settings=settings, stopped=False)
            c.pop("llama", None)
        elif a.create:
            if not a.image or not a.models:
                sys.exit("--create needs --image and --models")
            models = Path(a.models).resolve()
            models.mkdir(parents=True, exist_ok=True)
            dev = [d if ":" in d or "=" in d else f"{d}:{d}" for d in a.device]   # nvidia.com/gpu=all is a CDI name, kept as it is
            k = {"engine": a.engine, "name": a.name, "image": a.image, "binds": [f"{models}:/models:ro"],
                 "ports": [f"{a.llama_port}:8080"], "devices": dev, "security_opt": ["label=disable"] + a.security_opt,
                 "group_add": a.group_add, "run_args": a.run_arg, "restart": "unless-stopped", "models_in": "/models",
                 "base_args": ["--host", "0.0.0.0", "--port", "8080", "--jinja"] + a.base_arg + (["--api-key", a.api_key] if a.api_key else [])}
            c = dict(old, container=k, models=str(models), llama_port=a.llama_port)
            c.pop("llama", None)
            c.pop("settings", None)
        elif a.llama and Path(a.llama).exists() and a.models and Path(a.models).is_dir():
            c = dict(old, llama=str(Path(a.llama).resolve()), models=str(Path(a.models).resolve()), llama_port=a.llama_port,
                     base_args=(["--jinja"] if a.jinja else []) + a.base_arg + (["--api-key", a.api_key] if a.api_key else []))
            c.pop("container", None)
        else:
            sys.exit("--setup needs --adopt CONTAINER, or --llama (the llama-server program) and --models (the model folder)")
        c.update(listen=a.listen, port=a.port, token=secrets.token_urlsafe(24))
        save(c)
        print(f"Saved {CONFIG}.\nToken for the Settings page (shown once): {c['token']}\n"
              f"Runner address for the Settings page: http://<this machine's address>:{a.port}\n"
              f"Server address for the Settings page: http://<this machine's address>:{c['llama_port']}")
        if a.create:
            print(f"Managing the {a.engine} container {a.name} (image {a.image}, models in {c['models']}). It does not exist yet: "
                  "the runner creates it when you press Apply all on a model's card, after you have a model file here.")
        if a.adopt:
            print(f"Managing the {a.engine} container {a.adopt} (models in {c['models']}); it keeps running as it is.")
            devs = c["container"]["devices"]
            print("Devices it will get:", ", ".join(devs) if devs else
                  "none. If it uses a GPU, run setup again with --device /dev/dri (Vulkan) or --device /dev/kfd "
                  "--device /dev/dri (ROCm), or it will run on the CPU.")
            print("If a systemd service or Quadlet (~/.config/containers/systemd/) runs this container, turn it off: "
                  "it would replace the runner's container whenever the runner changes it.")
        elif not a.create:
            print(f"Stop any llama-server you started yourself on port {a.llama_port}; the runner starts its own.")
        return
    if not CONFIG.exists():
        sys.exit("run once with --setup first (see --help)")
    c = load()
    if c.get("settings") and not c.get("stopped") and not running(c):   # a container still running from before keeps running
        _launch_bg(c, c["settings"])
    threading.Thread(target=watchdog, daemon=True).start()
    srv = ThreadingHTTPServer((c.get("listen", "0.0.0.0"), int(c.get("port", 8090))), H)
    print(f"model runner listening on {c.get('listen')}:{c.get('port')}, llama-server on port {c['llama_port']}")
    # Stopping the runner (Ctrl-C, or a service manager's TERM) also stops a llama-server program it started, so none
    # is left behind holding the port. A container keeps running: it does not depend on the runner.
    signal.signal(signal.SIGTERM, lambda *a: sys.exit(0))
    try:
        srv.serve_forever()
    finally:
        if not c.get("container"):
            _stop(c)


if __name__ == "__main__":
    main()
