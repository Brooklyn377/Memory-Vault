#!/usr/bin/env python3
"""vault: chat with the Memory-Vault Assistant from a terminal, with a shell it can use on this device.

The model runs on the server; this program is its window and its hands here. Your messages go to the server, the
Assistant's answer streams back (GET /api/term/stream), and when it calls its shell tool the command comes here: it is
checked against the allow list, you are asked on a card if it is not on it, and it runs in one shell that stays open
(so ssh, pct enter and exit work). The output goes back to the server.

Kept on this device, in ~/.config/memory-vault: config.json (server, device name, output limit, thinking shown) and the
login (session, readable only by you). The allow list is kept on the server, the same on every device; only this program
changes it. Installed by cli/install.sh, which also writes version.json next to this file."""
import asyncio
import hashlib
import json
import os
import pty
import re
import secrets
import select
import shutil
import signal
import socket
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from prompt_toolkit import PromptSession
from prompt_toolkit.completion import Completer, Completion, ThreadedCompleter
from prompt_toolkit.filters import has_completions
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout import FloatContainer
from prompt_toolkit.layout.menus import CompletionsMenu, MultiColumnCompletionsMenu
from prompt_toolkit.patch_stdout import patch_stdout
from prompt_toolkit.output import ColorDepth
from prompt_toolkit.styles import Style
from rich.cells import cell_len
from rich.console import Console, Group
from rich.markdown import Markdown
from rich.markup import escape
from rich.panel import Panel
from rich.text import Text
from rich.theme import Theme

CONF = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "memory-vault"
CONFIG, SESSION = CONF / "config.json", CONF / "session"
SELF = Path(__file__).resolve()
VERSION = SELF.parent / "version.json"   # {"commit", "repo"}: written by install.sh and by an update
REPO = "Brooklyn377/Memory-Vault"
LIMIT, LIMIT_MIN, LIMIT_MAX = 30000, 2000, 200000

# The web app's themes (ui_nav.THEME_CSS): accent, muted and warning colours. Only text is coloured: the terminal's own
# background is never painted. code: the highlighting of code blocks in replies, for a dark or a light page.
THEMES = {
    "white": {"acc": "#2f6fed", "mut": "#677084", "warn": "#c2410c", "code": "ansi_light"},
    "blue": {"acc": "#6d9cff", "mut": "#98a2b5", "warn": "#fb923c", "code": "ansi_dark"},
    "purple": {"acc": "#8508bf", "mut": "#a8a8a8", "warn": "#fb923c", "code": "ansi_dark"},
    "candy": {"acc": "#3273dc", "mut": "#424242", "warn": "#b93a0b", "code": "ansi_light"},
}
THEME = "purple"
C = dict(THEMES[THEME])
console = None


def set_theme(name):
    """Colours for everything printed from now on (rich) and for the prompt and status line (prompt_toolkit)."""
    global console
    C.clear()
    C.update(THEMES.get(name) or THEMES[THEME])
    a, m = C["acc"], C["mut"]
    console = Console(force_terminal=True, highlight=False, theme=Theme({   # Markdown in replies, without backgrounds
        "markdown.code": f"bold {a}", "markdown.code_block": "none", "markdown.block_quote": m, "markdown.hr": m,
        "markdown.list": a, "markdown.item.number": a, "markdown.h1": f"bold underline {a}", "markdown.h1.border": a,
        "markdown.h2": f"bold {a}", "markdown.h3": f"bold {a}", "markdown.h4": f"italic {a}", "markdown.link": a,
        "markdown.link_url": f"underline {m}", "markdown.table.border": m, "markdown.table.header": f"bold {a}"}))


set_theme(THEME)


def _style(style):
    """red and yellow are the theme's warning colour, dim its muted one, acc its accent (thinking)."""
    return " ".join({"red": C["warn"], "yellow": C["warn"], "dim": C["mut"], "acc": C["acc"]}.get(w, w)
                    for w in style.split()) or None


def say(text, style=""):
    console.print(escape(str(text)), style=_style(style))


LOGO = """\
 ██╗   ██╗ █████╗ ██╗   ██╗██╗  ████████╗
 ██║   ██║██╔══██╗██║   ██║██║  ╚══██╔══╝
 ██║   ██║███████║██║   ██║██║     ██║
 ╚██╗ ██╔╝██╔══██║██║   ██║██║     ██║
  ╚████╔╝ ██║  ██║╚██████╔╝███████╗██║
   ╚═══╝  ╚═╝  ╚═╝ ╚═════╝ ╚══════╝╚═╝"""
STATUS_EVERY = 2   # seconds between looks at the Assistant's state


# ---------- config ----------
def load_config():
    try:
        d = json.loads(CONFIG.read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save_config(c):
    CONF.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG.with_suffix(".tmp")
    tmp.write_text(json.dumps(c, indent=1))
    os.replace(tmp, CONFIG)


def _private_write(path, text):
    """A file only you can read (the login)."""
    CONF.mkdir(parents=True, exist_ok=True)
    os.chmod(CONF, 0o700)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.chmod(path, 0o600)


# ---------- talking to the server ----------
class LoginNeeded(Exception):
    pass


class ServerError(Exception):
    pass


class Api:
    def __init__(self, base):
        self.base = base.rstrip("/")
        try:
            self.cookie = SESSION.read_text().strip()
        except OSError:
            self.cookie = ""

    def _open(self, req, timeout):
        if self.cookie:
            req.add_header("Cookie", f"session={self.cookie}")
        try:
            return urllib.request.urlopen(req, timeout=timeout)
        except urllib.error.HTTPError as e:
            if e.code == 401:
                raise LoginNeeded() from None
            try:
                detail = json.loads(e.read().decode("utf-8", "replace")).get("detail")
            except Exception:
                detail = e.reason
            raise ServerError(str(detail)) from None
        except (urllib.error.URLError, OSError) as e:
            raise ConnectionError(f"Cannot reach {self.base}: {getattr(e, 'reason', e)}. Check that the server is up, "
                                  "or change the address with /server.") from None

    def call(self, method, path, data=None, timeout=30):
        body = json.dumps(data).encode() if data is not None else None
        req = urllib.request.Request(self.base + path, data=body, method=method,
                                     headers={"Content-Type": "application/json"} if body else {})
        with self._open(req, timeout) as r:
            return json.loads(r.read().decode("utf-8", "replace") or "{}")

    def login(self, user, password):
        body = urllib.parse.urlencode({"username": user, "password": password}).encode()
        req = urllib.request.Request(self.base + "/api/login", data=body, method="POST",
                                     headers={"Content-Type": "application/x-www-form-urlencoded"})
        self.cookie = ""
        try:
            with self._open(req, 30) as r:
                for h in r.headers.get_all("Set-Cookie") or []:
                    m = re.match(r"\s*session=([^;]+)", h)
                    if m:
                        self.cookie = m.group(1)
        except (LoginNeeded, ServerError):
            return False
        if self.cookie:
            _private_write(SESSION, self.cookie)
        return bool(self.cookie)

    def stream(self, query):
        req = urllib.request.Request(self.base + "/api/term/stream?" + urllib.parse.urlencode(query))
        return self._open(req, 60)   # the server sends a ping every 15 seconds; a silent minute is a dead connection


# ---------- the read-only check ----------
SUBST = "Uses $(...) or backticks"
WRITES = "Writes to a file with >"
SUBSHELL = "Uses ( ) or <( )"


def tokenize(command):
    """One command line -> (parts, problems). A part is the words of one simple command; | || && ; & separate parts.
    Redirections are checked here: > and >> only to /dev/null, >&N to another output; < reads and is allowed."""
    parts, words, word, problems = [], [], None, []
    quote, i, n = "", 0, len(command)

    def end_word():
        nonlocal word
        if word is not None:
            words.append(word)
            word = None

    def end_part():
        end_word()
        if words:
            parts.append(list(words))
        words.clear()

    redirect = None   # a > or >> waiting for its target word
    while i < n:
        c = command[i]
        if quote == "'":
            if c == "'":
                quote = ""
            else:
                word += c
            i += 1
            continue
        if c == "`" or command.startswith("$(", i):   # the whole substitution is skipped: it is the problem, not its words
            if SUBST not in problems:
                problems.append(SUBST)
            if c == "`":
                j = command.find("`", i + 1)
                i = n if j < 0 else j + 1
            else:
                depth, i = 1, i + 2
                while i < n and depth:
                    depth += {"(": 1, ")": -1}.get(command[i], 0)
                    i += 1
            continue
        if quote == '"':
            if c == '"':
                quote = ""
            elif c == "\\" and i + 1 < n:
                word += command[i + 1]
                i += 1
            else:
                word += c
            i += 1
            continue
        if c in "'\"":
            quote, word = c, word or ""
            i += 1
            continue
        if c == "\\" and i + 1 < n:
            word = (word or "") + command[i + 1]
            i += 2
            continue
        if c.isspace():
            end_word()
            if redirect and words:
                pass
            i += 1
            continue
        if c == "#" and word is None:
            break   # a comment: the rest of the line is not run
        if c in "()":
            if SUBSHELL not in problems:
                problems.append(SUBSHELL)
            i += 1
            continue
        if c in "<>" or (c == "&" and command.startswith("&>", i)):
            fd = word if word is not None and word.isdigit() else None   # 2> : the 2 belongs to the redirection
            if fd is not None:
                word = None
            end_word()
            m = re.match(r"&?>>?&?|<<<|<<|<", command[i:])
            op = m.group(0)
            i += len(op)
            while i < n and command[i] == " ":
                i += 1
            t = re.match(r"[^\s|;&<>()]*", command[i:]).group(0)
            i += len(t)
            if op.startswith("<"):
                continue   # reading a file
            if op.endswith("&") and t.isdigit():
                continue   # 2>&1: to another output
            if t.strip("'\"") == "/dev/null":
                continue
            if WRITES not in problems:
                problems.append(WRITES)
            continue
        if c in "|&;":
            end_part()
            i += 2 if command[i:i + 2] in ("||", "&&") else 1
            continue
        word = (word or "") + c
        i += 1
    end_part()
    return parts, problems


FIND_BAD = ("-exec", "-execdir", "-ok", "-okdir", "-delete", "-fprint", "-fprint0", "-fprintf", "-fls")
JOURNAL_BAD = ("--vacuum-size", "--vacuum-time", "--vacuum-files", "--rotate", "--flush", "--sync", "--relinquish-var",
               "--smart-relinquish-var", "--setup-keys", "--update-catalog")
SSH_ARG = set("BbcDEeFIiJLlmOoPpQRSWw")   # ssh options that take a value


def _special(words):
    """The stricter rules for some commands on the list: a problem, or ""."""
    name, rest = words[0], words[1:]
    if name == "find":
        bad = next((w for w in rest if w in FIND_BAD), None)
        return f"find with {bad}" if bad else ""
    if name == "date":
        bad = next((w for w in rest if w in ("-s", "--set") or w.startswith("--set=") or (w.startswith("-s") and len(w) > 2)), None)
        return f"date with {bad}" if bad else ""
    if name == "ip":
        if len(rest) >= 2 and rest[0] in ("addr", "address", "route", "link") and rest[1] == "show":
            return ""
        return "Not on the allow list: " + " ".join(words)
    if name == "journalctl":
        bad = next((w for w in rest if w.split("=")[0] in JOURNAL_BAD), None)
        return f"journalctl with {bad}" if bad else ""
    if name == "hostname":
        bad = next((w for w in rest if not w.startswith("-") or w in ("-F", "--file", "-b", "--boot")), None)
        return f"hostname with {bad}" if bad else ""
    return ""


SED_RANGE = re.compile(r"(\d+|\$)(,(\d+|\$))?p")
SED_BAD = "sed with something other than -n and a line range like 1,30p"
AWK_BAD = "awk with system, getline, |, @, a > after print, or an option other than -F and -v"
AWK_PRINT_TO = re.compile(r"\bprintf?\b[^;}\n]*>")


def _sed(words):
    """Built in, not on the list: sed -n with one line range (N,Mp, Np, N,$p) prints lines and nothing else."""
    ok = (len(words) >= 3 and words[1] == "-n" and SED_RANGE.fullmatch(words[2])
          and not any(w.startswith("-") and w != "-" for w in words[3:]))
    return "" if ok else SED_BAD


def _awk(words):
    """Built in, not on the list: awk that cannot run a command, write a file or load code."""
    i = 1
    while i < len(words) and words[i].startswith("-") and words[i] != "-":
        w = words[i]
        if w == "--":
            i += 1
            break
        if w in ("-F", "-v"):
            i += 2
        elif w[:2] in ("-F", "-v"):
            i += 1
        else:
            return AWK_BAD   # other options write files (--dump-variables, --profile, -o), load code (-f, -i, -l, -E) or debug
    if i >= len(words):
        return AWK_BAD
    prog = words[i].replace("||", "")   # || is "or"; a single | pipes to or from a command
    if any(x in prog for x in ("system", "getline", "|", "@")) or AWK_PRINT_TO.search(prog):
        return AWK_BAD
    return ""


BUILT_IN = {"sed": _sed, "awk": _awk}


def _ssh_inner(words):
    """ssh's words -> (problem, the remote command or "")."""
    i = 1
    while i < len(words) and words[i].startswith("-") and words[i] != "--":
        w = words[i]
        if w[1:2] in ("o", "F"):
            return f"ssh with {w[:2]}", ""   # -o ProxyCommand=... and a config file can run commands here
        if w[-1] in SSH_ARG and len(w) == 2:
            i += 1
        i += 1
    if i < len(words) and words[i] == "--":
        i += 1
    return "", " ".join(words[i + 1:])


def _matches(words, entry):
    e = entry.split()
    return bool(e) and words[:len(e)] == e


def check(command, allow):
    """-> [(problem, the part it is about)]: empty means the command runs without a card."""
    parts, problems = tokenize(command)
    out = [(p, "") for p in problems]
    for words in parts:
        hit = [e for e in allow if _matches(words, e)]
        rule = BUILT_IN.get(words[0])
        if rule:
            bad = rule(words)
            if not bad:
                continue   # allowed by the built-in rule, whatever the list holds
            if not hit:
                out.append((bad, " ".join(words)))
                continue
        if not hit:
            text = " ".join(words)
            out.append((f"Not on the allow list: {text}", text))
            continue
        if any(len(e.split()) > 1 or e.split()[0] != words[0] for e in hit):
            continue   # allowed by an entry longer than the bare command name: the stricter rules do not apply
        if words[0] == "ssh":
            bad, inner = _ssh_inner(words)
            if bad:
                out.append((bad, " ".join(words)))
            elif inner:
                out += check(inner, allow)
            continue
        bad = _special(words)
        if bad:
            out.append((bad, " ".join(words)))
    return out


# ---------- the shell ----------
ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(\x07|\x1b\\)|\x1b[()][0-9A-Za-z]|\x1b[=>]")
ASK_PASSWORD = re.compile(r"(?i)(password|passphrase|pin)[^\n]*:\s*$")
ASK_QUESTION = re.compile(r"(?i)\((yes/no[^)]*|y/n)\)\??\s*:?\s*$")
ASK_USER = re.compile(r"(?i)username for '[^'\n]*':\s*$")   # git over http asks this before the password
QUIET = 1.5   # seconds without output before a bare end marker is typed (after ssh, pct enter, exit, or a stopped command)


def _opener(command):
    """A command that opens or closes a shell (ssh to a host without a command, pct enter, exit, su...): the end marker can
    only be typed once the new shell is there."""
    try:
        parts, _ = tokenize(command)
    except Exception:
        return False
    if len(parts) != 1:
        return False
    w = parts[0]
    if w[0] in ("exit", "logout", "su", "bash", "sh", "zsh", "ash") or w[:2] == ["pct", "enter"]:
        return True
    if w[0] == "sudo" and any(x in ("-i", "-s", "su", "bash", "sh") for x in w[1:]):
        return True
    if w[0] == "ssh":
        return _ssh_inner(w)[1] == "" and not _ssh_inner(w)[0]
    return False


class Shell:
    """One shell that stays open for the chat, in a terminal of its own. After each command an end marker is printed
    (with the exit code and where the shell is), which is how the end of a command is known wherever the shell is."""

    def __init__(self):
        self.token = secrets.token_hex(6)
        self.mark = re.compile(r"__VD" + self.token + r"_(\d+)_(\d+)__(.*?)__")
        self.seq = 0
        self.buf = ""
        self.cv = threading.Condition()
        self.alive = True
        sh = shutil.which("bash") or shutil.which("sh") or "/bin/sh"
        env = dict(os.environ, PAGER="cat", SYSTEMD_PAGER="cat", GIT_PAGER="cat", TERM="dumb", PS1="", PS2="",
                   HISTFILE="/dev/null")
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            try:
                os.execvpe(sh, [sh, "--noprofile", "--norc"] if sh.endswith("bash") else [sh], env)
            finally:
                os._exit(127)
        threading.Thread(target=self._reader, daemon=True).start()
        self.where = "?"
        self.write("stty -echo 2>/dev/null\n")
        self.run(":", lambda t: None, lambda k, t: "", threading.Event())   # takes the echo of the line above off the next output

    def _reader(self):
        while True:
            try:
                r, _, _ = select.select([self.fd], [], [], 1)
                if not r:
                    continue
                data = os.read(self.fd, 65536)
            except OSError:
                data = b""
            with self.cv:
                if not data:
                    self.alive = False
                    self.cv.notify_all()
                    return
                self.buf += data.decode("utf-8", "replace")
                self.cv.notify_all()

    def write(self, text):
        os.write(self.fd, text.encode())

    def _marker(self, seq):
        # The exit code is kept first; stty -echo and the empty prompts also go into a shell that ssh or pct enter opened
        return (f"__vd=$?; stty -echo 2>/dev/null; PS1=''; PS2=''; export PAGER=cat SYSTEMD_PAGER=cat 2>/dev/null; "
                f"printf '\\n__VD%s_%s_%s__%s@%s:%s__\\n' '{self.token}' '{seq}' \"$__vd\" "
                f"\"$(id -un 2>/dev/null)\" \"$(hostname 2>/dev/null || cat /etc/hostname 2>/dev/null)\" \"$PWD\"\n")

    def run(self, command, show, ask, stop):
        """Run one line. show(text): output for the screen, as it comes. ask(kind, text) -> what you typed, for a password
        ("password") or a question ("question"). stop: an Event, set by Ctrl-C or Stop answer.
        -> {"code", "where", "output", "stopped", "secs"}."""
        self.seq += 1
        seq, began = self.seq, time.time()
        with self.cv:
            self.buf = ""
        bare = _opener(command)
        if bare:
            self.write(command + "\n")
        else:   # one compound command: read whole before it runs, so nothing typed after it is taken as its input
            self.write("{ " + command + "\n}; " + self._marker(seq))
        out, shown, last, sent_bare, stopped, typed = "", 0, time.time(), 0.0, False, []
        while True:
            with self.cv:
                self.cv.wait(0.2)
                new, self.buf = self.buf, ""
                alive = self.alive
            if new:
                out += new
                last = time.time()
            clean = self._clean(out)
            if len(clean) > shown:   # whole lines to the screen as they come
                nl = clean.rfind("\n", shown) + 1
                if nl > shown:
                    show(clean[shown:nl])
                    shown = nl
            m = None
            for x in self.mark.finditer(out):
                if x.group(1) == str(seq):
                    m = x
            if m:
                code, self.where = int(m.group(2)), m.group(3)
                body = self._clean(out[:m.start()])
                if len(body) > shown:
                    show(body[shown:] + ("\n" if not body.endswith("\n") else ""))
                for t in typed:   # what you typed for it, said where it was typed
                    body = body.replace(t[0], t[0] + t[1], 1) if t[0] in body else body + t[1]
                return {"code": code, "where": self.where, "output": body.strip("\n"), "stopped": stopped,
                        "secs": time.time() - began}
            if not alive:
                return {"code": -1, "where": self.where, "output": self._clean(out).strip("\n") + "\n(the shell ended)",
                        "stopped": stopped, "secs": time.time() - began, "dead": True}
            if stop.is_set() and not stopped:
                stopped, bare = True, True
                self.write("\x03")
                last = time.time()
                continue
            quiet = time.time() - last
            tail = self._clean(out).rsplit("\n", 1)[-1]
            if quiet >= 0.3 and tail.strip() and (ASK_PASSWORD.search(tail) or ASK_QUESTION.search(tail)
                                                       or ASK_USER.search(tail)):
                kind = "password" if ASK_PASSWORD.search(tail) else "question"
                if len(clean) > shown:
                    show(clean[shown:] + "\n")
                    shown = len(clean)
                answer = ask(kind, tail.strip())
                self.write(answer + "\n")
                typed.append((tail.strip(), " [password typed by the person]" if kind == "password" else " [answered by the person]"))
                out += "\n"
                last = time.time()
                continue
            if bare and quiet >= QUIET and time.time() - sent_bare >= 3:
                self.write(self._marker(seq))   # typed again after each quiet spell: a shell that was closing may have eaten it
                sent_bare = time.time()

    def _clean(self, text):
        text = ANSI.sub("", text).replace("\r\n", "\n")
        lines = []
        for line in text.split("\n"):
            line = line.rsplit("\r", 1)[-1] if "\r" in line.rstrip("\r") else line.rstrip("\r")
            if self.token in line or line.startswith("__vd=$?"):   # the end marker, and its echo in a shell that echoes
                continue
            lines.append(line)
        return "\n".join(lines)

    def close(self):
        try:
            os.kill(self.pid, signal.SIGHUP)
        except OSError:
            pass


# ---------- the program ----------
HELP = [
    ("/chats", "list your chats"),
    ("/new", "start a new terminal chat"),
    ("/switch <chat>", "open a chat: its number from /chats, or its id"),
    ("/stop", "stop the answer being written"),
    ("/todo", "this chat's to-do list; /todo add <text>, /todo done <n>, /todo delete <n>"),
    ("/allow", "the allow list; /allow add <command>, /allow remove <command>"),
    ("/memory", "what the Assistant remembers; /memory show <n>, /memory delete <n>"),
    ("/skills", "your skills; /skills show <n>, /skills delete <n>, /skills approve <n>, /skills discard <n>"),
    ("/limit <characters>", "output the Assistant gets per command"),
    ("/thinking_show on|off", "show or hide the model's thinking here (it thinks either way)"),
    ("/theme white|blue|purple|candy", "the colours, like the web app's themes"),
    ("/server", "change the server's address"),
    ("/quit", "leave (Ctrl-D does too)"),
]


def when(mid):
    """A message id (YYYYMMDD-HHMMSS-xxxx) -> "today 14:02", "yesterday 21:40", "Dec 12" or "Dec 12 2025"."""
    try:
        t = time.strptime(mid[:15], "%Y%m%d-%H%M%S")
    except (TypeError, ValueError):
        return ""
    day = time.strftime("%Y%m%d", t)
    if day == time.strftime("%Y%m%d"):
        return time.strftime("today %H:%M", t)
    if day == time.strftime("%Y%m%d", time.localtime(time.time() - 86400)):
        return time.strftime("yesterday %H:%M", t)
    return time.strftime("%b %-d" if t.tm_year == time.localtime().tm_year else "%b %-d %Y", t)


class Suggest(Completer):
    """Suggestions, shown on the status line: after / the commands, then the values a command takes, and after /switch
    your terminal chats by title. Runs in a thread (ThreadedCompleter), so reading the chat list never stops your typing."""
    VALUES = {"/theme": list(THEMES), "/thinking_show": ["on", "off"], "/todo": ["add", "done", "delete"],
              "/allow": ["add", "remove"],
              "/memory": ["show", "delete"], "/skills": ["show", "delete", "approve", "discard"]}

    def __init__(self, app):
        self.app = app

    def get_completions(self, document, event):
        text = document.text_before_cursor
        if not text.startswith("/") or "\n" in text:
            return
        word, space, rest = text.partition(" ")
        if not space:
            for c, d in HELP:
                name = c.split()[0]
                if name.startswith(word):
                    yield Completion(name, -len(text))
            for sk in self.app.skill_lists(fresh=False)[0]:   # your skills, after the commands
                if ("/" + sk["name"]).startswith(word):
                    yield Completion("/" + sk["name"], -len(text))
            return
        if " " in rest:
            return
        if word == "/switch":
            for c in self.app.terminal_chats(fresh=False):
                if rest.lower() in c["title"].lower() or c["id"].startswith(rest):
                    yield Completion(c["id"], -len(rest), display=c["title"])
            return
        for v in self.VALUES.get(word, []):
            if v.startswith(rest):
                yield Completion(v, -len(rest))


class Interrupt(Exception):
    """A command came in while you were typing: the prompt steps aside and comes back with your text."""


class App:
    def __init__(self):
        self.cfg = load_config()
        self.api = None
        self.chat = "new"
        self.session = secrets.token_hex(8)   # this window: a command it started is known as its own after a reconnect
        self.shell = None
        self.session_allow = []   # "this session" answers: gone when this window closes
        set_theme(self.cfg.get("theme", THEME))
        self.status = None   # the Assistant's state from /api/term/status, for the line under the input
        keys = KeyBindings()

        @keys.add("escape", filter=has_completions, eager=True)
        def _close(event):   # Esc closes the menu and keeps what you typed
            event.current_buffer.cancel_completion()
        depth = ColorDepth.TRUE_COLOR if os.environ.get("COLORTERM") in ("truecolor", "24bit") else None
        self.prompt = PromptSession(bottom_toolbar=self.toolbar, refresh_interval=0.5, style=self.pt_style(),
                                    color_depth=depth, completer=ThreadedCompleter(Suggest(self)),
                                    complete_while_typing=True, reserve_space_for_menu=0,
                                    key_bindings=keys)
        for c in self.prompt.layout.walk():   # no pop-up menu: the suggestions go on the status line (toolbar)
            if isinstance(c, FloatContainer):
                c.floats = [f for f in c.floats if not isinstance(f.content, (CompletionsMenu, MultiColumnCompletionsMenu))]   # 0: the input stays at the bottom
        self.chat_cache = (0.0, [])
        self.skill_cache = (0.0, ([], []))   # (when read, (skills, drafts)) for the suggestions and /name
        self.last_sug = None   # the suggestions last shown, kept while the next ones are worked out
        self.in_main = False   # the message input (lines above and below it), not a card's question   # (when read, terminal chats) for the menu
        self.secret = PromptSession()
        self.events = None
        self.jobs = None
        self.done = set()   # (mid, n) handled in this window
        self.stops = {}     # (mid, n) -> Event of the command running or waiting
        self.printed = {}   # message id -> what of it is on screen
        self.listed = []    # the chat ids /chats showed, by number
        self.titles = {}    # chat id -> title, for the welcome box after /switch
        self.stream_gen = 0
        self.think_buf = ""
        self.typing = False

    # --- the look: welcome, status line, colours ---
    def pt_style(self):
        a, m = C["acc"], C["mut"]
        return Style.from_dict({"mark": f"bold {a}", "bottom-toolbar": f"noreverse {a}", "bottom-toolbar.text": a,
                                "why": m, "opt": m, "pick": f"bold underline {a}", "rule": f"noinherit {m}"})

    def terminal_chats(self, fresh=True):
        """Your terminal chats from every device, the newest first. fresh=False (the menu): read again after 5 seconds."""
        at, got = self.chat_cache
        if fresh or time.time() - at > 5:
            try:
                got = [c for c in self.api.call("GET", "/api/chat/list?terminal=1")["chats"] if c.get("terminal")]
            except Exception:
                if fresh:
                    raise
            self.chat_cache = (time.time(), got)
            self.titles.update({c["id"]: c["title"] for c in got})
        return got

    def skill_lists(self, fresh=True):
        """(skills, drafts) from the server. fresh=False (the suggestions): read again after 5 seconds."""
        at, got = self.skill_cache
        if fresh or time.time() - at > 5:
            try:
                d = self.api.call("GET", "/api/skills")
                got = (d["skills"], d["drafts"])
            except Exception:
                if fresh:
                    raise
            self.skill_cache = (time.time(), got)
        return got

    @staticmethod
    def chat_meta(c):
        return " · ".join(x for x in (c.get("terminal", ""), when(c.get("last", ""))) if x)

    def suggestions(self):
        """The status line while there are suggestions: their names, the one Tab picked underlined; cut to the width."""
        buf = self.prompt.default_buffer
        st = buf.complete_state
        if st is None and buf.text.startswith("/"):   # new ones are being worked out: keep the last ones, no flicker
            return self.last_sug
        if not st or not st.completions:
            self.last_sug = None
            return None
        names = [c.display_text for c in st.completions]
        cur = st.complete_index
        width = max(20, console.size.width - 1)
        start = 0
        if cur is not None:   # slide the window so the picked one shows
            while start < cur and len("  ".join(names[start:cur + 1])) + 2 > width:
                start += 1
        out, used = [], 0
        if start:
            out.append(("class:opt", "… "))
            used = 2
        for i in range(start, len(names)):
            piece = names[i] + "  "
            if used + len(piece) > width - 2:
                out.append(("class:opt", "…"))
                break
            out.append(("class:pick" if i == cur else "class:opt", names[i]))
            out.append(("", "  "))
            used += len(piece)
        self.last_sug = out
        return out

    def rule(self):
        """A grey line across the screen: above and below your input, so your messages stand apart from the replies."""
        try:
            width = self.prompt.app.output.get_size().columns
        except Exception:
            width = console.size.width
        return "─" * max(1, width)

    def toolbar(self):
        """Under the input: while you type a message, a line closing the input, then the status line."""
        line = self.status_line()
        if not self.in_main:
            return line
        parts = [("", line)] if isinstance(line, str) else list(line)
        return [("class:rule", self.rule())] + ([("", "\n")] + parts if line else [])

    def status_line(self):
        """The line under the input: the suggestions while you type a /command, else the Assistant's state, this call's
        tokens, its context."""
        try:
            sug = self.suggestions()
        except Exception:
            sug = None
        if sug:
            return sug
        s = self.status
        if not s:
            return ""
        if s.get("unreached"):
            return [("class:why", "Assistant: no status (server not reached)")]
        if s["state"] == "not loaded":
            return "Assistant: not loaded"
        if s["state"] == "waiting for its turn" and s.get("why"):
            return [("", "Assistant: waiting for its turn · "), ("class:why", s["why"])]
        return f"Assistant: {s['state']} · {s['tokens']:,} tokens · context {s['used']:,} / {s['ctx']:,}"

    def _status_thread(self):
        while True:
            try:
                self.status = self.api.call("GET", "/api/term/status", timeout=5)
            except (LoginNeeded, ServerError):
                self.status = None   # the stream asks for the login; a server without this endpoint shows no line
            except Exception:
                self.status = {"unreached": True}
            time.sleep(STATUS_EVERY)

    def welcome(self, chat):
        """Clears the screen, shows the logo and the box, then moves to the bottom: the input stays there."""
        a, m = C["acc"], C["mut"]
        console.clear()
        wide = console.size.width >= max(cell_len(x) for x in LOGO.splitlines())
        try:
            commit = (json.loads(VERSION.read_text()).get("commit") or "")[:7]
        except (OSError, ValueError):
            commit = ""
        body = Text()
        for label, value in (("Server", self.cfg.get("server", "")), ("Device", self.cfg.get("device", "")), ("Chat", chat)):
            body.append(f"{label:<9}", style=m)
            body.append(f"{value}\n")
        body.append("\n/help commands · /chats your chats\nCtrl-C stops a command · Ctrl-D leaves", style=m)
        box = Panel(body, title=Text("Memory-Vault CLI" + (f" · {commit}" if commit else ""), style=f"bold {a}"),
                    title_align="left", border_style=a, expand=False)
        shown = Group(Text(LOGO if wide else "VAULT", style=f"bold {a}"), box)
        used = len(console.render_lines(shown, console.options, pad=False))
        console.print(shown)
        console.file.write("\n" * max(0, console.size.height - used - 4))   # 4: the input between its lines, the status line
        console.file.flush()

    # --- setup ---
    async def ask(self, text, default="", password=False):
        s = self.secret if password else self.prompt
        return (await s.prompt_async(text, default=default, is_password=password)).strip()

    async def setup(self):
        if not self.cfg.get("server"):
            self.cfg["server"] = await self.ask("Server address (like http://10.10.0.5:8000): ")
            save_config(self.cfg)
        if not self.cfg.get("device"):
            name = ""
            while not name:
                name = " ".join((await self.ask("Name for this device (the Assistant sees it): ")).split())[:80]
            self.cfg["device"] = name
            save_config(self.cfg)
        self.cfg.setdefault("limit", LIMIT)
        self.api = Api(self.cfg["server"])
        while True:
            try:
                ver = await asyncio.to_thread(self.api.call, "GET", "/api/term/version")
                break
            except LoginNeeded:
                await self.login(bool(self.api.cookie))
            except ConnectionError as e:
                say(e, "red")
                self.cfg["server"] = await self.ask("Server address (like http://10.10.0.5:8000): ", self.cfg["server"])
                save_config(self.cfg)
                self.api = Api(self.cfg["server"])
        await self.update(ver)

    async def login(self, forgotten):
        if forgotten:
            say("The server has forgotten this login (it restarted). Log in again.", "yellow")
        while True:
            user = await self.ask("Username: ")
            pw = await self.ask("Password: ", password=True)
            if await asyncio.to_thread(self.api.login, user, pw):
                say("Logged in.", "green")
                return
            say("Wrong username or password.", "red")

    async def update(self, ver):
        try:
            mine = hashlib.sha256(SELF.read_bytes()).hexdigest()
        except OSError:
            return
        if not ver.get("sha256") or ver["sha256"] == mine:
            return
        try:
            v = json.loads(VERSION.read_text())
        except (OSError, ValueError):
            v = {}
        server, cli = ver.get("commit") or "unknown", v.get("commit") or "unknown"
        a = await self.ask(f"The server runs {server[:12]}; this CLI is {cli[:12]}. Update now? [Y/n] ")
        if a.lower() not in ("", "y", "yes"):
            say("Not updated. Some commands may fail until you update.", "yellow")
            return
        try:
            if not ver.get("commit"):
                raise RuntimeError("the server does not know which commit it runs")
            repo = v.get("repo") or REPO
            url = f"https://raw.githubusercontent.com/{repo}/{ver['commit']}/cli/vault.py"
            data = await asyncio.to_thread(lambda: urllib.request.urlopen(url, timeout=60).read())
            if hashlib.sha256(data).hexdigest() != ver["sha256"]:
                raise RuntimeError("the downloaded file does not match the server's copy (sha256)")
            compile(data, str(SELF), "exec")
            tmp = SELF.with_suffix(".new")
            tmp.write_bytes(data)
            os.replace(tmp, SELF)
            VERSION.write_text(json.dumps({"commit": ver["commit"], "repo": repo}))
        except Exception as e:
            say(f"The update failed: {e}. This CLI is unchanged and may not work with this server: run the install line "
                "from the README.", "red")
            return
        say(f"Updated to {ver['commit'][:12]}. Restarting.", "green")
        os.execv(sys.executable, [sys.executable, str(SELF)] + sys.argv[1:])

    # --- the stream ---
    def _stream_thread(self, gen, loop):
        """Reads the server's events for the open chat; reconnects after a drop, for as long as this chat is open."""
        pause = 1
        while gen == self.stream_gen:
            q = {"chat": self.chat, "session": self.session, "device": self.cfg["device"],
                 "where": self.shell.where if self.shell else "", "limit": self.cfg.get("limit", LIMIT)}
            try:
                with self.api.stream(q) as r:
                    pause = 1
                    for raw in r:
                        if gen != self.stream_gen:
                            return
                        line = raw.decode("utf-8", "replace").strip()
                        if line.startswith("data:"):
                            try:
                                ev = json.loads(line[5:])
                            except ValueError:
                                continue
                            loop.call_soon_threadsafe(self.events.put_nowait, ev)
                            if ev.get("type") == "taken":
                                return
            except LoginNeeded:
                loop.call_soon_threadsafe(self.events.put_nowait, {"type": "login"})
                return
            except (ConnectionError, ServerError, OSError, ValueError):
                pass
            if gen != self.stream_gen:
                return
            time.sleep(pause)
            pause = min(pause * 2, 10)

    def open_stream(self):
        self.stream_gen += 1
        if self.chat in ("", "new"):
            return
        threading.Thread(target=self._stream_thread, args=(self.stream_gen, asyncio.get_running_loop()), daemon=True).start()

    async def handle_events(self):
        while True:
            ev = await self.events.get()
            kind = ev.get("type")
            if kind == "hello":
                if ev.get("terminal") and not self.shell:
                    await self.start_shell()
            elif kind == "message":
                self.show_message(ev["message"])
            elif kind == "think":
                if self.cfg.get("thinking_show"):
                    self.think_buf += ev.get("text", "")
                    while "\n" in self.think_buf:
                        line, self.think_buf = self.think_buf.split("\n", 1)
                        say(line, "acc")
            elif kind == "shell":
                k = (ev["mid"], ev["n"])
                if k not in self.done and k not in self.stops:
                    self.stops[k] = threading.Event()
                    await self.jobs.put(ev)
                    self.interrupt()
            elif kind == "cancel":
                e = self.stops.get((ev["mid"], ev["n"]))
                if e:
                    e.set()
            elif kind == "taken":
                say("This chat was opened in another terminal.", "yellow")
                self.chat = "new"
            elif kind == "login":
                await self.jobs.put({"type": "login"})
                self.interrupt()

    def interrupt(self):
        if self.typing and self.prompt.app.is_running:
            self.prompt.app.exit(exception=Interrupt())

    # --- showing messages ---
    def show_message(self, m):
        p = self.printed.setdefault(m["id"], {"text": False, "work": 0, "reply": False, "status": ""})
        if not p["text"]:
            p["text"] = True
            if not m.get("mine_now"):
                say(f"› {m.get('text', '')}", "bold")
        for line in (m.get("work") or [])[p["work"]:]:
            say(f"  ▸ {line}", "cyan")
        p["work"] = len(m.get("work") or [])
        st = m.get("status", "")
        if st != p["status"]:
            p["status"] = st
            if st == "working" and m.get("note"):
                say(m["note"], "dim")
            if st == "queued" and m.get("note"):
                say(m["note"], "dim")
        if m.get("reply") and not p["reply"] and st in ("replied", "error", "stopped"):
            p["reply"] = True
            if self.think_buf:
                say(self.think_buf, "acc")
                self.think_buf = ""
            if st == "replied":
                console.print(Markdown(m["reply"], code_theme=C["code"]))
            else:
                say(m["reply"], "red" if st == "error" else "yellow")
            if m.get("web"):
                for w in m["web"]:
                    say(f"  web: {w.get('url') or w.get('query')}", "dim")

    # --- the shell and its cards ---
    async def start_shell(self):
        self.shell = await asyncio.to_thread(Shell)

    def tell_asking(self, ev):
        """Tell the server you are being asked about this command, so the Assistant is free for other chats until you
        answer. Nothing waits for it: if it does not arrive, the server frees the Assistant by itself after a while."""
        def go():
            try:
                self.api.call("POST", "/api/term/asking", {"mid": ev["mid"], "n": ev["n"]})
            except Exception:
                pass
        threading.Thread(target=go, daemon=True).start()

    async def card(self, command, problems):
        """-> once, session, always or deny."""
        say(f"The Assistant wants to run on {self.cfg['device']}, in {self.shell.where}:", "bold yellow")
        say(f"  {command}")
        for p, _ in problems:
            say(p, "yellow")
        while True:
            a = (await self.ask("[o] once  [s] this session  [a] always  [d] deny ")).lower()
            if a in ("o", "s", "a", "d"):
                return {"o": "once", "s": "session", "a": "always", "d": "deny"}[a]

    async def run_job(self, ev):
        k = (ev["mid"], ev["n"])
        stop = self.stops.get(k) or threading.Event()
        try:
            if stop.is_set():
                return
            if not self.shell or not self.shell.alive:
                await self.start_shell()
            try:
                allow = (await asyncio.to_thread(self.api.call, "GET", "/api/term/allow"))["allow"]
            except Exception as e:
                say(f"Could not read the allow list ({e}); asking you.", "yellow")
                allow = []
            command = ev["command"]
            problems = check(command, allow + self.session_allow)
            if problems:
                self.tell_asking(ev)
                what = await self.card(command, problems)
                if stop.is_set():
                    return
                if what == "deny":
                    await self.post("/api/term/result", {"mid": ev["mid"], "n": ev["n"], "denied": True})
                    return
                parts = [part for _, part in problems if part]
                if what == "session":
                    self.session_allow += parts
                elif what == "always":
                    for part in parts:
                        entry = await self.ask("Save to the allow list: ", part)
                        if entry:
                            try:
                                await asyncio.to_thread(self.api.call, "POST", "/api/term/allow", {"do": "add", "entry": entry})
                            except ServerError as e:
                                say(str(e), "yellow")
            await self.post("/api/term/started", {"mid": ev["mid"], "n": ev["n"], "session": self.session})
            say(f"$ {command}", "bold")
            loop = asyncio.get_running_loop()

            def ask(kind, text):
                self.tell_asking(ev)
                return asyncio.run_coroutine_threadsafe(self.ask(
                    "Type it (the Assistant does not see it): " if kind == "password" else "Your answer: ",
                    password=kind == "password"), loop).result()
            try:
                loop.add_signal_handler(signal.SIGINT, stop.set)   # Ctrl-C stops the command, not this program
            except (NotImplementedError, RuntimeError):
                pass
            try:
                r = await asyncio.to_thread(self.shell.run, command, lambda t: console.print(escape(t), end="", style=_style("dim")),
                                            ask, stop)
            finally:
                try:
                    loop.remove_signal_handler(signal.SIGINT)
                except (NotImplementedError, RuntimeError):
                    pass
            if r.get("dead"):
                self.shell = None
            out, limit = r["output"], int(self.cfg.get("limit", LIMIT))
            await self.post("/api/term/result", {"mid": ev["mid"], "n": ev["n"], "code": r["code"], "secs": r["secs"],
                                                 "where": r["where"], "output": out[-limit:], "size": len(out), "limit": limit,
                                                 "stopped": r["stopped"]})
        finally:
            self.done.add(k)
            self.stops.pop(k, None)

    async def post(self, path, data):
        """Sends a result, again and again while the server cannot be reached: a command's result is never lost to a drop."""
        while True:
            try:
                return await asyncio.to_thread(self.api.call, "POST", path, data)
            except ServerError:
                return None   # the server no longer waits for it (the answer was stopped)
            except LoginNeeded:
                await self.login(True)
            except ConnectionError:
                await asyncio.sleep(2)

    # --- commands you type ---
    async def command(self, text):
        word, _, rest = text.partition(" ")
        rest = rest.strip()
        if word == "/help":
            for c, d in HELP:
                say(f"{c:<31} {d}")
        elif word == "/chats":
            chats = await asyncio.to_thread(self.terminal_chats)
            self.listed = [c["id"] for c in chats]
            if not chats:
                say("No terminal chats yet. Type a message to start one.", "dim")
            wide = max((len(c["title"]) for c in chats), default=0)
            for i, c in enumerate(chats, 1):
                line = Text(f"{i:>3}. {c['title']:<{wide}}   ", style="bold" if c["id"] == self.chat else "")
                line.append(self.chat_meta(c), style=C["mut"])
                console.print(line)
        elif word == "/new":
            self.chat, self.printed = "new", {}
            self.welcome("new terminal chat")
            self.open_stream()
        elif word == "/switch":
            cid = self.listed[int(rest) - 1] if rest.isdigit() and 0 < int(rest) <= len(self.listed) else rest
            if not cid:
                say("Give a chat: its number from /chats, or its id.", "yellow")
                return
            web = (await asyncio.to_thread(self.api.call, "GET", "/api/chat/list"))["chats"]
            if cid in {c["id"] for c in web if not c.get("terminal")}:
                say("That is a web chat: open it in the web app. vault opens terminal chats only.", "yellow")
                return
            await asyncio.to_thread(self.terminal_chats)   # for the title in the box
            self.chat, self.printed = cid, {}
            self.welcome(self.titles.get(cid, cid))
            self.open_stream()
        elif word == "/stop":
            msgs = (await asyncio.to_thread(self.api.call, "GET", "/api/chat?chat=" + urllib.parse.quote(self.chat)))["messages"]
            busy = [m for m in msgs if m["status"] == "working"]
            if not busy:
                say("Nothing is being answered in this chat.", "yellow")
                return
            await asyncio.to_thread(self.api.call, "POST", "/api/chat/stop", {"id": busy[-1]["id"]})
        elif word == "/todo":
            sub, _, arg = rest.partition(" ")
            q = "/api/chat/todo"
            if sub in ("add", "done", "delete"):
                d = {"chat": self.chat, "do": sub}
                d.update({"text": arg} if sub == "add" else {"n": arg.strip()})
                steps = (await asyncio.to_thread(self.api.call, "POST", q, d))["steps"]
            else:
                steps = (await asyncio.to_thread(self.api.call, "GET", q + "?chat=" + urllib.parse.quote(self.chat)))["steps"]
            for s in steps:
                say(f"{s['n']:>3}. [{'x' if s['done'] else ' '}] {s['text']}" + (" (required)" if s.get("required") else ""),
                    "dim" if s["done"] else "")
            if not steps:
                say("The to-do list is empty.", "dim")
        elif word == "/allow":
            sub, _, arg = rest.partition(" ")
            if sub in ("add", "remove"):
                lst = (await asyncio.to_thread(self.api.call, "POST", "/api/term/allow", {"do": sub, "entry": arg}))["allow"]
            else:
                lst = (await asyncio.to_thread(self.api.call, "GET", "/api/term/allow"))["allow"]
            for e in lst:
                say(f"  {e}")
            for e in self.session_allow:
                say(f"  {e}  (this session)", "dim")
        elif word == "/memory":
            sub, _, arg = rest.partition(" ")
            mems = (await asyncio.to_thread(self.api.call, "GET", "/api/memory"))["memories"]
            if sub in ("show", "delete"):
                arg = arg.strip()
                if not (arg.isdigit() and 0 < int(arg) <= len(mems)):
                    say(f"There is no memory number {arg}: /memory lists them.", "yellow")
                    return
                m = mems[int(arg) - 1]
                if sub == "show":
                    line = Text(m["name"] + "  ", style="bold")
                    line.append(m["description"], style=C["mut"])
                    console.print(line)
                    say(m["text"])
                else:
                    r = await asyncio.to_thread(self.api.call, "POST", "/api/memory", {"do": "delete", "name": m["name"]})
                    say(r["said"])
                return
            if not mems:
                say("No memories yet.", "dim")
            wide = max((len(m["name"]) for m in mems), default=0)
            for i, m in enumerate(mems, 1):
                line = Text(f"{i:>3}. {m['name']:<{wide}}   ")
                line.append(m["description"], style=C["mut"])
                console.print(line)
        elif word == "/skills":
            sub, _, arg = rest.partition(" ")
            sk, dr = await asyncio.to_thread(self.skill_lists)
            arg = arg.strip()
            if sub in ("show", "delete"):
                if not (arg.isdigit() and 0 < int(arg) <= len(sk)):
                    say(f"There is no skill number {arg}: /skills lists them.", "yellow")
                    return
                one = sk[int(arg) - 1]
                if sub == "show":
                    line = Text(one["name"] + "  ", style="bold")
                    line.append(one["description"], style=C["mut"])
                    console.print(line)
                    say(one["text"])
                else:
                    r = await asyncio.to_thread(self.api.call, "POST", "/api/skills", {"do": "delete", "name": one["name"]})
                    say(r["said"])
                return
            if sub in ("approve", "discard"):
                if not (arg.isdigit() and 0 < int(arg) <= len(dr)):
                    say(f"There is no draft number {arg}: /skills lists them.", "yellow")
                    return
                r = await asyncio.to_thread(self.api.call, "POST", "/api/skills", {"do": sub, "name": dr[int(arg) - 1]["name"]})
                say(r["said"])
                self.skill_cache = (0.0, ([], []))
                return
            if not sk:
                say("No skills yet.", "dim")
            wide = max((len(x["name"]) for x in sk + dr), default=0)
            for i, x in enumerate(sk, 1):
                line = Text(f"{i:>3}. {x['name']:<{wide}}   ")
                line.append(x["description"], style=C["mut"])
                console.print(line)
            if dr:
                say("Waiting for your approval:", "bold")
                for i, x in enumerate(dr, 1):
                    line = Text(f"{i:>3}. {x['name']:<{wide}}   ")
                    line.append(x["description"] + ("  (new version)" if x.get("new_version") else ""), style=C["mut"])
                    console.print(line)
        elif word == "/limit":
            if rest:
                n = int(rest.replace(",", "")) if rest.replace(",", "").isdigit() else 0
                if not LIMIT_MIN <= n <= LIMIT_MAX:
                    say("Change it with /limit <number> (2,000 to 200,000).", "yellow")
                    return
                self.cfg["limit"] = n
                save_config(self.cfg)
                self.open_stream()   # the server learns the new limit when the stream opens again
            say(f"Output the Assistant gets per command: {self.cfg.get('limit', LIMIT):,} characters. Change it with "
                "/limit <number> (2,000 to 200,000).")
        elif word == "/thinking_show":
            if rest not in ("on", "off"):
                say("/thinking_show on or /thinking_show off", "yellow")
                return
            self.cfg["thinking_show"] = rest == "on"
            save_config(self.cfg)
            say("Thinking shown." if rest == "on" else "Thinking hidden. It is still on the Thinking tab.")
        elif word == "/theme":
            if rest:
                if rest not in THEMES:
                    say("/theme white, blue, purple or candy", "yellow")
                    return
                self.cfg["theme"] = rest
                save_config(self.cfg)
                set_theme(rest)
                self.prompt.style = self.pt_style()
            say(f"Colours: {self.cfg.get('theme', THEME)}.")
        elif word == "/server":
            self.cfg["server"] = await self.ask("Server address (like http://10.10.0.5:8000): ", self.cfg.get("server", ""))
            save_config(self.cfg)
            self.api = Api(self.cfg["server"])
            self.open_stream()
        elif word in ("/quit", "/exit"):
            raise EOFError()
        else:
            sk, dr = await asyncio.to_thread(self.skill_lists)
            if word[1:] in {x["name"] for x in sk + dr}:   # /name of a skill: a message; the server refuses a draft's
                await self.send(text)
                return
            say(f"There is no command or skill {word}. Type /help for the commands, /skills for the skills.", "yellow")

    async def send(self, text):
        r = await asyncio.to_thread(self.api.call, "POST", "/api/term/send",
                                    {"text": text, "chat": self.chat, "device": self.cfg["device"]})
        self.printed[r["id"]] = {"text": True, "work": 0, "reply": False, "status": ""}
        if r["chat"] != self.chat:
            self.chat, self.printed = r["chat"], {r["id"]: self.printed[r["id"]]}
            self.open_stream()

    async def main(self):
        self.events, self.jobs = asyncio.Queue(), asyncio.Queue()
        with patch_stdout(raw=True):
            await self.setup()
            threading.Thread(target=self._status_thread, daemon=True).start()
            self.welcome("new terminal chat")
            asyncio.get_running_loop().create_task(self.handle_events())
            draft = ""
            while True:
                while not self.jobs.empty():   # commands and logins first; your typing waits for them
                    job = await self.jobs.get()
                    try:
                        if job.get("type") == "login":
                            await self.login(True)
                            self.open_stream()
                        else:
                            await self.run_job(job)
                    except (ConnectionError, ServerError) as e:
                        say(e, "red")
                try:
                    self.typing = True
                    menu = draft == "/switch "   # /switch on its own: open with the menu of chats
                    self.in_main = True
                    text = (await self.prompt.prompt_async(
                        lambda: [("class:rule", self.rule() + "\n"), ("class:mark", "› ")], default=draft,
                        pre_run=(lambda: self.prompt.app.current_buffer.start_completion()) if menu else None)).strip()
                    console.print(self.rule(), style=C["mut"], soft_wrap=True)   # your message stays between two lines
                    draft = ""
                except Interrupt:
                    draft = self.prompt.default_buffer.text
                    continue
                except KeyboardInterrupt:
                    draft = ""
                    continue
                except EOFError:
                    break
                finally:
                    self.typing = False
                    self.in_main = False
                if not text:
                    continue
                if text == "/switch":
                    draft = "/switch "
                    continue
                try:
                    if text.startswith("/"):
                        await self.command(text)
                    else:
                        await self.send(text)
                except EOFError:
                    break
                except LoginNeeded:
                    await self.login(True)
                except (ConnectionError, ServerError) as e:
                    say(e, "red")
        self.stream_gen += 1
        if self.shell:
            self.shell.close()


def main():
    try:
        asyncio.run(App().main())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
