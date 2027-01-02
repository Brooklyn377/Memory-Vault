"""Terminal chats: a chat started in the CLI (cli/vault.py) on one of your devices. The Assistant answers it with its own
prompt (ui_chat.TERM_SYS) and has a shell on that device.

The chat worker and the web service are separate processes, so they talk through files under STATE/term, the same way the
sandbox's cards do:
- attached/<chat>.json: a CLI has this chat open now. The web service rewrites it every few seconds while the CLI's stream is
  connected; one older than FRESH is a CLI that is gone.
- req/<message>.json: the command the Assistant is waiting on. The CLI gets it through its stream, checks it against the
  allow list on the device, asks you if it must, runs it and posts the result. "started" says which CLI started it.
- res/<message>-<n>.json: that result, read and removed by the worker.
No timer ends a command: its answer waits for the terminal, as a card waits for you. Stop answer ends the wait. The
Assistant itself is free for other chats meanwhile (ui_chat._Place): at once when the CLI asks you something or is closed,
and after FREE_AFTER seconds when the command is still running.

The allow list (allow.json) is kept here so it is the same on every device, and only the CLI changes it. The check itself
runs in the CLI, on the device that runs the commands."""
import hashlib
import json
import os
import time
from pathlib import Path

import agent
from sandbox import Refused

DIR = agent.STATE / "term"
REQ, RES, ATT = DIR / "req", DIR / "res", DIR / "attached"
ALLOW = DIR / "allow.json"
FRESH = 15   # seconds: a CLI whose stream has not written its attached file for this long is gone
FREE_AFTER = 30   # seconds a command may take before its answer is paused and the Assistant is free for other chats
LIMIT = 30000   # characters of output per command, until the CLI says its own
CLI = Path(__file__).resolve().parent / "cli" / "vault.py"   # this server's copy of the CLI: the one a CLI updates to

# Commands that run without a card. An entry allows every command whose first words are the entry's words. The CLI adds
# stricter rules for find, date, ip, journalctl and hostname, and has built-in rules, outside this list, for
# sed -n with a line range and for awk that cannot run commands or write files (see cli/vault.py).
DEFAULT_ALLOW = ["ls", "cat", "head", "tail", "grep", "find", "stat", "du", "df", "free", "uptime", "ps", "top -b", "journalctl",
                 "systemctl status", "ip", "ss", "lsblk", "zpool status", "zfs list", "pct list", "pct config", "qm list",
                 "docker ps", "podman ps", "uname", "whoami", "hostname", "date", "ssh", "pct enter", "exit"]

CLOSED = "The terminal was closed while this command was running. Whether it finished is unknown. The shell is new: it is at {where}."
DENIED = ("The person DENIED this command, so it did not run. Do not run it again: go on another way, or tell the person what "
          "you could not do.")
NOT_TERMINAL = "This is not a terminal chat, so there is no shell."
ONE_LINE = "The command must be one line. Nothing ran. Send each line as its own shell call."


def _write(p, d):
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False))
    os.replace(tmp, p)


def _read(p):
    try:
        d = json.loads(p.read_text())
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


def _safe(name):
    """A chat or message id as a file name: they are made by ui_chat (digits, dashes, hex), anything else is refused."""
    name = str(name or "")
    if not name or not all(c.isalnum() or c in "-_" for c in name):
        raise ValueError("that is not a chat or message id")
    return name


# ---------- which chats are terminal chats ----------
def device(cid):
    """The device a terminal chat was started on, or "" for a chat of the web page."""
    import ui_chat
    return str(ui_chat._meta().get(str(cid or ""), {}).get("terminal") or "")


def attach(cid, session, dev, where, limit):
    """The CLI's stream has this chat open: written every few seconds while it is connected."""
    _write(ATT / f"{_safe(cid)}.json", {"session": session, "device": dev, "where": where, "limit": limit, "seen": time.time()})


def attached(cid):
    """What the CLI that has this chat open said about itself, or None if no CLI has it open now."""
    d = _read(ATT / f"{_safe(cid)}.json")
    return d if d and time.time() - float(d.get("seen") or 0) < FRESH else None


def detach(cid, session):
    p = ATT / f"{_safe(cid)}.json"
    d = _read(p)
    if d and d.get("session") == session:
        p.unlink(missing_ok=True)


def _limit(cid):
    a = attached(cid)
    if a:
        try:
            return int(a["limit"])
        except (KeyError, TypeError, ValueError):
            pass
    import ui_chat
    try:
        return int(ui_chat._meta().get(cid, {}).get("term_limit") or LIMIT)
    except (TypeError, ValueError):
        return LIMIT


def fill(cid):
    """The terminal prompt's placeholders for this chat."""
    return {"{DEVICE}": device(cid) or "the person's device", "{SHELL_CHARS}": f"{_limit(cid):,}"}


# ---------- the shell tool (in the chat worker) ----------
def shell(command, chat):
    """The shell tool: hand one line to the CLI of this terminal chat and wait for what it sends back, for as long as it
    takes. chat is assistant_tools.CHAT: id (the message), chat, cancel() (Stop answer), wait(bool) (the chat page says the
    answer waits for the terminal), pause() (the Assistant is free for other chats until this returns)."""
    cid, mid = str(chat.get("chat") or ""), _safe(chat.get("id"))
    cancel, wait = chat.get("cancel"), chat.get("wait") or (lambda on: None)
    pause = chat.get("pause") or (lambda: None)
    if not device(cid):
        raise Refused(NOT_TERMINAL)
    command = str(command or "").strip()
    if not command:
        raise Refused("Give the command to run. Nothing ran.")
    if "\n" in command or "\r" in command:
        raise Refused(ONE_LINE)
    n, began = time.time_ns(), time.monotonic()
    q, a = REQ / f"{mid}.json", RES / f"{mid}-{n}.json"
    _write(q, {"n": n, "chat": cid, "command": command, "at": time.time(), "started": ""})
    agent.log(f"terminal: the Assistant asked to run on {device(cid)}: {' '.join(command.split())[:160]}")
    waiting = False
    try:
        while True:
            got = _read(a) if a.exists() else None
            if got:
                return result_text(got)
            if cancel and cancel():
                return "STOPPED by the person while it waited. Whether the command ran is unknown."
            gone = attached(cid) is None
            if gone != waiting:
                waiting = gone
                wait(gone)
            if gone or time.monotonic() - began >= FREE_AFTER or (_read(q) or {}).get("asking"):
                pause()
            time.sleep(0.5)
    finally:
        if waiting:
            wait(False)
        q.unlink(missing_ok=True)
        a.unlink(missing_ok=True)


def result_text(r):
    """What the CLI sent back -> the words the Assistant reads (approved 2026-12-15)."""
    where = str(r.get("where") or "an unknown place")
    if r.get("denied"):
        return DENIED
    if r.get("closed"):
        return CLOSED.format(where=where)
    out, secs = str(r.get("output") or ""), float(r.get("secs") or 0)
    size, limit = int(r.get("size") or len(out)), int(r.get("limit") or LIMIT)
    cut = (f"The output is {size:,} characters; the last {limit:,} are below. Nothing more was kept: run the command again "
           f"narrowed with grep, head or tail to see other parts.\n") if size > len(out) else ""
    if r.get("stopped"):
        return f"STOPPED by the person after {secs:.1f} seconds. It did not finish. The shell is now at {where}. Output so far:\n{cut}{out}"
    return f"EXIT CODE {r.get('code')} after {secs:.1f} seconds. The shell is now at {where}. OUTPUT:\n{cut}{out or '(no output)'}"


# ---------- the CLI's side (in the web service) ----------
def pending(cid):
    """The commands of this chat waiting for the CLI: [{"mid", "n", "command", "started"}]."""
    out = []
    for p in REQ.glob("*.json") if REQ.is_dir() else []:
        d = _read(p)
        if d and d.get("chat") == cid:
            out.append({"mid": p.stem, "n": d.get("n"), "command": d.get("command", ""), "started": d.get("started", "")})
    return sorted(out, key=lambda x: x["mid"])


def _request(mid, n):
    d = _read(REQ / f"{_safe(mid)}.json")
    if not d or d.get("n") != n:
        raise ValueError("that command is no longer waiting (the answer was stopped, or it was already answered)")
    return d


def started(mid, n, session):
    """The CLI started this command (after your card, if it needed one)."""
    d = _request(mid, n)
    d["started"] = str(session)
    _write(REQ / f"{_safe(mid)}.json", d)


def asking(mid, n):
    """The CLI asks you something about this command (a card, a password, a question): the Assistant does not wait for it."""
    d = _request(mid, n)
    d["asking"] = True
    _write(REQ / f"{_safe(mid)}.json", d)


def finish(mid, n, result):
    """The CLI's result for this command: handed to the worker."""
    _request(mid, n)
    keep = {k: result.get(k) for k in ("code", "secs", "where", "output", "size", "limit", "stopped", "denied", "closed")}
    keep["output"] = str(keep["output"] or "")
    _write(RES / f"{_safe(mid)}-{int(n)}.json", keep)
    import ui_chat
    m = ui_chat._load(mid)
    what = "denied" if keep["denied"] else "closed" if keep["closed"] else "stopped" if keep["stopped"] else f"exit {keep['code']}"
    agent.log(f"terminal: ran on {device(ui_chat.chat_of(m)) if m else '?'}: {what}")


def reattached(cid, session, where):
    """A CLI opened this chat. A command that a CLI before it had started can no longer finish: the shell it ran in is gone."""
    for p in pending(cid):
        if p["started"] and p["started"] != session:
            try:
                finish(p["mid"], p["n"], {"closed": True, "where": where})
            except ValueError:
                pass


# ---------- the allow list ----------
def allow_list():
    d = _read(ALLOW)
    if d is None or not isinstance(d.get("allow"), list):
        return list(DEFAULT_ALLOW)
    return [str(x) for x in d["allow"]]


def _entry(text):
    e = " ".join(str(text or "").split())
    if not e:
        raise ValueError("give the command to add or remove, like: /allow add systemctl restart")
    if len(e) > 200:
        raise ValueError("an entry is at most 200 characters")
    return e


def allow_add(text):
    e = _entry(text)
    cur = allow_list()
    if e in cur:
        raise ValueError(f"{e} is already on the allow list")
    _write(ALLOW, {"allow": cur + [e]})
    agent.log(f"terminal: added to the allow list: {e}")
    return allow_list()


def allow_remove(text):
    e = _entry(text)
    cur = allow_list()
    if e not in cur:
        raise ValueError(f"{e} is not on the allow list")
    _write(ALLOW, {"allow": [x for x in cur if x != e]})
    agent.log(f"terminal: removed from the allow list: {e}")
    return allow_list()


# ---------- the CLI's own updates ----------
def version():
    """What a CLI compares itself with: this server's commit, its copy of the CLI's sha256."""
    import updates
    try:
        sha = hashlib.sha256(CLI.read_bytes()).hexdigest()
    except OSError:
        sha = ""
    return {"commit": updates.installed_now(), "sha256": sha}
