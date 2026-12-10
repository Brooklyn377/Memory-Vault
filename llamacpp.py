"""Settings > Updates, llama.cpp: which llama.cpp release this container's llama-server was built from, the newest release
on GitHub, and switching to it or putting the previous build back. Both run /usr/local/bin/memory-agent-llama as its own
systemd job (UNIT), so the build goes on whatever happens to the web service. Its output goes to LOG, which the page shows.
The external servers are updated by their own runners, from their section on the Servers card."""
import json
import os
import re
import subprocess
import time
import urllib.request
from pathlib import Path

import agent

TOOL = "/usr/local/bin/memory-agent-llama"
UNIT = "update-llama-cpp"   # not memory-*: the updater's rollback restarts every running memory-* unit
LOG = agent.STATE / "llama_update.log"
CHECK = agent.STATE / "llama_check.json"
REL = Path("/etc/memory-agent/llama-release")   # written by the tool: the release the llama-server in use was built from
BIN = Path("/opt/llama.cpp/build/bin/llama-server")
BACKEND = Path("/etc/memory-agent/backend")
TAG = re.compile(r"b\d+|v\d+(?:\.\d+){1,3}")   # a build (b13075, one for every change) or a release (v1.1.1)
API = "https://api.github.com/repos/ggml-org/llama.cpp/releases"


def _read(p):
    try:
        return p.read_text().strip()
    except OSError:
        return ""


def built():
    """The release the llama-server in use was built from ("b7342"), or "commit abc1234" when that was not recorded (a
    build from the installer)."""
    r = _read(REL)
    if r:
        return r
    try:
        out = subprocess.run([str(BIN), "--version"], capture_output=True, text=True, timeout=20)
        m = re.search(r"\(([0-9a-f]{7,})\)", out.stdout + out.stderr)
    except (OSError, subprocess.TimeoutExpired):
        m = None
    return "commit " + (m.group(1) if m else "unknown")


def previous():
    """The build kept from before the last switch, or "" when none is kept."""
    if not BIN.with_name("llama-server.prev").is_file():
        return ""
    return _read(REL.with_name("llama-release.prev")) or "commit unknown"


def _num(tag):
    return tuple(int(x) for x in re.findall(r"\d+", tag))


def newer(built_now, tag, built_at="", tag_at=""):
    """True if tag (a release or a build) is newer than the one in use: always when the one in use was not recorded; by
    number when both are the same kind; else by when GitHub published them."""
    if not TAG.fullmatch(tag or "") or tag == built_now:
        return False
    if not TAG.fullmatch(built_now):
        return True
    if built_now[0] == tag[0]:
        return _num(tag) > _num(built_now)
    return bool(built_at and tag_at) and tag_at > built_at


def status():
    try:
        c = json.loads(CHECK.read_text())
        c = c if isinstance(c, dict) else {}
    except (OSError, ValueError):
        c = {}
    b = built()
    latest, build = str(c.get("latest") or ""), str(c.get("build") or "")
    at = c.get("published") if isinstance(c.get("published"), dict) else {}
    return {"built": b, "previous": previous(), "backend": _read(BACKEND) or "cpu", "latest": latest, "build": build,
            "available": newer(b, latest, at.get(b, ""), at.get(latest, "")),
            "build_available": build != latest and newer(b, build, at.get(b, ""), at.get(build, "")),
            "at": c.get("at", 0), "error": str(c.get("error") or ""), "running": running()}


def check():
    """Ask GitHub for llama.cpp's newest release. A failed check keeps what the last good one found."""
    try:
        old = json.loads(CHECK.read_text())
        old = old if isinstance(old, dict) else {}
    except (OSError, ValueError):
        old = {}
    st = {"at": time.time(), "latest": str(old.get("latest") or ""), "build": str(old.get("build") or ""),
          "published": old.get("published") if isinstance(old.get("published"), dict) else {}, "error": ""}

    def get(path):
        req = urllib.request.Request(API + path, headers={"Accept": "application/vnd.github+json", "User-Agent": "memory-agent"})
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.load(r)
    try:
        rel = get("/latest")   # the newest release (GitHub's "latest": not a pre-release)
        tag = str(rel.get("tag_name") or "")
        if not TAG.fullmatch(tag):
            raise ValueError(f"GitHub gave {tag[:40]!r} as the newest release")
        pub = {tag: str(rel.get("published_at") or "")}
        builds = [r for r in get("?per_page=20") if re.fullmatch(r"b\d+", str(r.get("tag_name") or ""))]   # builds are pre-releases
        if not builds:
            raise ValueError("GitHub listed no recent llama.cpp build")
        build = str(builds[0]["tag_name"])
        pub[build] = str(builds[0].get("published_at") or "")
        b = built()
        if TAG.fullmatch(b) and b not in pub:   # when the one in use came out, to compare a build with a release
            try:
                pub[b] = str(get("/tags/" + b).get("published_at") or "")
            except Exception:
                pass
        st.update(latest=tag, build=build, published=pub)
    except Exception as e:
        st["error"] = f"{type(e).__name__}: {str(e)[:150]}"
    tmp = CHECK.with_suffix(".tmp")
    tmp.write_text(json.dumps(st))
    os.replace(tmp, CHECK)
    return status()


def running():
    return subprocess.run(["systemctl", "is-active", "--quiet", UNIT], timeout=10).returncode == 0


def _run(*args):
    if running():
        raise ValueError("a llama.cpp update is already running")
    subprocess.run(["systemctl", "reset-failed", UNIT], capture_output=True, timeout=10)
    r = subprocess.run(["systemd-run", f"--unit={UNIT}", "--collect", "--quiet",
                        f"--property=StandardOutput=truncate:{LOG}", f"--property=StandardError=append:{LOG}",
                        TOOL, *args], capture_output=True, text=True, timeout=30)
    if r.returncode:
        raise ValueError(f"could not start it: {(r.stderr or r.stdout).strip()[:200]}")


def update(tag):
    """Build that release and switch to it, as its own systemd job."""
    tag = str(tag or "")
    if not TAG.fullmatch(tag):
        raise ValueError("that is not a llama.cpp release or build name (like v1.1.1 or b13075)")
    _run(tag)
    agent.log(f"update: llama.cpp {tag} started from the Settings page")


def put_back():
    """Put the previous build back, as its own systemd job (it is quick: no build)."""
    was = previous()
    if not was:
        raise ValueError("no previous llama.cpp is kept")
    _run("--previous")
    agent.log(f"update: the previous llama.cpp {was} put back from the Settings page")


def progress():
    try:
        lines = LOG.read_text(errors="replace").splitlines()[-60:]
    except OSError:
        lines = []
    return {"running": running(), "log": lines}
