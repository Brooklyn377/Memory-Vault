"""The CLI's side of the web service (cli/vault.py talks to these; term.py has the rest). Registered from ui_extra.register().

GET /api/term/stream is one long response of server-sent events, one JSON object per "data:" line:
  hello    {"chat", "terminal"}                     first, once
  message  {"message"}                              a message of this chat, at the start (the newest few) and each time it changes
  shell    {"mid", "n", "command"}                  a command the Assistant waits on (sent again after a reconnect)
  cancel   {"mid", "n"}                             that command is no longer wanted (Stop answer): stop it if it runs
  think    {"text"}                                 the Assistant's thinking while it answers this chat
  taken    {}                                       another CLI opened this chat; this stream ends
While it is connected to a terminal chat it keeps term.attach() fresh, so the Assistant knows a terminal is there."""
import asyncio
import json
import time

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse

import term
import thinklog
import ui_chat

TICK = 0.5        # seconds between looks at the files
BEAT = 3          # seconds between rewrites of the attached file
PING = 15         # seconds between keep-alive comments
FIRST = 6         # messages sent when the stream opens


class _Messages:
    """This chat's messages, read again only when their file changed."""

    def __init__(self, cid):
        self.cid, self.files, self.sent = cid, {}, {}

    def changed(self):
        out = []
        paths = list(ui_chat.CHAT.glob("*.json")) if ui_chat.CHAT.exists() else []
        live = set()
        for p in paths:
            try:
                mt = p.stat().st_mtime_ns
            except OSError:
                continue
            live.add(p)
            old = self.files.get(p)
            if old and old[0] == mt:
                continue
            try:
                m = json.loads(p.read_text())
            except (OSError, ValueError):
                continue
            self.files[p] = (mt, m if ui_chat.chat_of(m) == self.cid else None)
        for p in [p for p in self.files if p not in live]:
            self.files.pop(p)
        for mt, m in sorted((v for v in self.files.values() if v[1]), key=lambda v: v[1]["id"]):
            key = json.dumps(m, sort_keys=True, ensure_ascii=False)
            if self.sent.get(m["id"]) != key:
                self.sent[m["id"]] = key
                out.append(m)
        return out


class _Thinking:
    """New thinking of the Assistant from its call log (thinklog.py), from the moment the stream opened."""

    def __init__(self):
        self.path, self.pos = None, 0
        files = sorted(thinklog.DIR.glob("think-*.jsonl"))
        if files:
            self.path = files[-1]
            try:
                self.pos = self.path.stat().st_size
            except OSError:
                self.pos = 0

    def read(self):
        out = []
        files = sorted(thinklog.DIR.glob("think-*.jsonl"))
        if not files:
            return out
        if self.path != files[-1]:   # a new hour's file: read the rest of the old one first, then the new one from its start
            out += self._from(self.path) if self.path else []
            self.path, self.pos = files[-1], 0
        return out + self._from(self.path)

    def _from(self, path):
        try:
            with open(path, "rb") as f:
                f.seek(self.pos)
                data = f.read()
        except OSError:
            return []
        end = data.rfind(b"\n") + 1
        self.pos += end
        out = []
        for line in data[:end].decode("utf-8", "replace").splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("m") == "pa" and r.get("k") == "r" and r.get("s"):
                out.append(r["s"])
        return out


def _event(kind, **d):
    return "data: " + json.dumps({"type": kind, **d}, ensure_ascii=False) + "\n\n"


def assistant_status():
    """-> {"state", "tokens", "used", "ctx", "why"}. state is the Thinking tab's word: idle, reading prompt, thinking,
    answering, generating, waiting for its turn or not loaded. tokens: made in the call running now."""
    import ui_think
    s = ui_think.slots("pa")
    if not s.get("up"):
        return {"state": "not loaded", "tokens": 0, "used": 0, "ctx": 0, "why": ""}
    kind = ""
    for p in ui_think._files()[-2:][::-1]:   # the kind of its newest log line, as the Thinking tab reads it
        recs = ui_think._records(p, "pa")
        if recs:
            kind = recs[-1].get("k") if recs[-1].get("k") in ("r", "o") else ""
            break
    if s.get("busy"):
        state = ("thinking" if kind == "r" else "answering" if kind == "o" else "generating") if s.get("decoded") else "reading prompt"
    else:
        state = "waiting for its turn" if s.get("wait") else "idle"
    return {"state": state, "tokens": int(s.get("decoded") or 0) if s.get("busy") else 0, "used": int(s.get("used") or 0),
            "ctx": int(s.get("ctx") or 0), "why": s.get("why", "") if state == "waiting for its turn" else ""}


def register(app, authed):
    router = APIRouter()

    def need(request: Request):
        if not authed(request):
            raise HTTPException(status_code=401, detail="login required")

    async def body(request):
        try:
            d = await request.json()
        except ValueError:
            raise HTTPException(status_code=400, detail="the request is not JSON")
        if not isinstance(d, dict):
            raise HTTPException(status_code=400, detail="the request is not a JSON object")
        return d

    @router.get("/api/term/version")
    def version(request: Request):
        need(request)
        return term.version()

    @router.get("/api/term/status")
    def status(request: Request):
        """The Assistant's state for the CLI's status line, in the Thinking tab's words. Asks only the Assistant's server
        (/api/think/stats asks every model's, too heavy to call every 2 seconds)."""
        need(request)
        return assistant_status()

    @router.get("/api/term/allow")
    def allow(request: Request):
        need(request)
        return {"allow": term.allow_list()}

    @router.post("/api/term/allow")
    async def allow_change(request: Request):
        """Add or remove one entry of the allow list. Only the CLI does this: the web page has no editor for it."""
        need(request)
        d = await body(request)
        try:
            if d.get("do") == "add":
                return {"allow": term.allow_add(d.get("entry"))}
            if d.get("do") == "remove":
                return {"allow": term.allow_remove(d.get("entry"))}
            raise ValueError("do is add or remove")
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))

    @router.post("/api/term/send")
    async def send(request: Request):
        """A message from the CLI. A new chat it starts is a terminal chat of that device; in a chat of the web page it is an
        ordinary message (that chat keeps its own prompt and has no shell)."""
        need(request)
        d = await body(request)
        chat, dev = str(d.get("chat") or ""), " ".join(str(d.get("device") or "").split())[:80]
        if not dev:
            raise HTTPException(status_code=400, detail="the CLI did not say which device it runs on")
        mine = chat in ("", "new") or bool(term.device(chat))
        try:
            m = ui_chat.send(d.get("text", ""), chat, terminal=dev if mine else "")
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        return {"id": m["id"], "chat": m["chat"]}

    @router.post("/api/term/started")
    async def started(request: Request):
        need(request)
        d = await body(request)
        try:
            term.started(str(d.get("mid", "")), d.get("n"), str(d.get("session", "")))
        except ValueError as e:
            raise HTTPException(status_code=409, detail=str(e))
        return {"ok": True}

    @router.post("/api/term/asking")
    async def asking(request: Request):
        """The CLI asks the person something about this command: the Assistant is free for other chats meanwhile."""
        need(request)
        d = await body(request)
        try:
            term.asking(str(d.get("mid", "")), d.get("n"))
        except ValueError as e:
            raise HTTPException(status_code=409, detail=str(e))
        return {"ok": True}

    @router.post("/api/term/result")
    async def result(request: Request):
        need(request)
        d = await body(request)
        try:
            term.finish(str(d.get("mid", "")), d.get("n"), d)
        except ValueError as e:
            raise HTTPException(status_code=409, detail=str(e))
        return {"ok": True}

    @router.get("/api/term/stream")
    async def stream(request: Request, chat: str, session: str, device: str = "", where: str = "", limit: int = term.LIMIT):
        need(request)
        cid = chat
        if not any(c["id"] == cid for c in ui_chat.chats(True)):
            raise HTTPException(status_code=404, detail="there is no such chat")
        dev = term.device(cid)
        limit = max(2000, min(int(limit), 200000))
        if dev:
            term.attach(cid, session, device, where, limit)
            term.reattached(cid, session, where)
            ui_chat._set_meta(cid, term_limit=limit)   # the prompt keeps saying this limit while no CLI is open

        async def gen():
            msgs, think = _Messages(cid), _Thinking()
            sent = {}   # (mid, n) of the commands sent to this CLI, still waiting
            beat = ping = time.time()
            first = await asyncio.to_thread(msgs.changed)
            yield _event("hello", chat=cid, terminal=dev)
            for m in first[-FIRST:]:
                yield _event("message", message=m)
            try:
                while not await request.is_disconnected():
                    now = time.time()
                    if dev:
                        a = await asyncio.to_thread(term.attached, cid)
                        if a and a.get("session") != session:
                            yield _event("taken")
                            return
                        if now - beat >= BEAT:
                            await asyncio.to_thread(term.attach, cid, session, device, where, limit)
                            beat = now
                        waiting = await asyncio.to_thread(term.pending, cid)
                        live = set()
                        for p in waiting:
                            k = (p["mid"], p["n"])
                            live.add(k)
                            if k not in sent and p["started"] in ("", session):
                                sent[k] = True
                                yield _event("shell", mid=p["mid"], n=p["n"], command=p["command"])
                        for k in [k for k in sent if k not in live]:
                            sent.pop(k)
                            yield _event("cancel", mid=k[0], n=k[1])
                    changed = await asyncio.to_thread(msgs.changed)
                    for m in changed:
                        yield _event("message", message=m)
                    answering = any(v[1] and v[1].get("status") == "working" and not v[1].get("paused")   # paused: the
                                    for v in msgs.files.values())   # thinking in the log is another chat's
                    texts = await asyncio.to_thread(think.read)
                    if answering:
                        for t in texts:
                            yield _event("think", text=t)
                    if now - ping >= PING:
                        yield ": ping\n\n"
                        ping = now
                    await asyncio.sleep(TICK)
            finally:
                if dev:
                    term.detach(cid, session)

        return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})

    app.include_router(router)
