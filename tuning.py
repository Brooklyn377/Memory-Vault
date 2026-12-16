"""Pipeline limits: the numbers that cap what each job reads and keeps. Defaults equal the old hardcoded values.
tuning.get('key') reads the saved value at call time and falls back to the default.
The range of each limit is the usual one: a value outside it is saved with a warning. -1 means no limit (OFF_AS
says what that is where it is not "unlimited"). Nothing is ever refused: a value below the lowest that works as
intended (floor) is saved with a warning too."""
import json
import os
from pathlib import Path

FILE = Path("/var/lib/memory-agent/tuning.json")
# key, model, label, what it does, default, usual lowest, usual highest, services to restart (blank = live)
REG = [
    ("sweep.min_quote_chars", "qwen", "Shortest quote accepted for a fact", "A fact is kept only if its quote is at least this long and appears word for word in the chat part. Lower lets weaker quotes through. The Sweeper is told this number with each chunk.", 15, 6, 200, ""),
    ("questions.max_open", "qwen", "Ask queue size", "Most open questions at once. The Sweeper stops queuing hygiene cards when it is full.", 25, 5, 200, "memory-web, memory-sweep"),
    ("review.retries", "gpt", "Retries on a chunk the Reviewer rejects", "How often the Sweeper is asked to redo a chunk the Reviewer disliked before the facts are dropped.", 1, 0, 5, "memory-sweep"),
    ("review.min_quote_chars", "gpt", "Shortest quote the Reviewer's checks accept", "Used by the task check, file tracker, curator and map pass to confirm a quote is really in the text.", 12, 6, 200, ""),
    ("review.recap_chars", "gpt", "Recap length the gate sees", "The Sweeper's recap is cut to this many characters before the Reviewer reads it.", 600, 200, 5000, "memory-sweep"),
    ("review.quote_chars", "gpt", "Quote length the gate sees", "Each fact's quote is cut to this many characters before the Reviewer reads it.", 200, 100, 2000, "memory-sweep"),
    ("reviewer.note_chars", "gpt", "Summary text read per task scan", "How much of a summary the Reviewer reads when looking for unfinished tasks.", 6000, 1000, 40000, "memory-review-worker"),
    ("files.window", "gpt", "File check: characters around each mention", "Text kept on each side of a file name when the Reviewer reads chats about a file.", 1500, 300, 8000, "memory-filechanges"),
    ("files.excerpt_chars", "gpt", "File check: chat text per call", "Most chat text sent to the Reviewer in one file check.", 12000, 3000, 60000, "memory-filechanges"),
    ("chat.page_messages", "chat", "Chat: messages loaded at a time", "The Chat page opens on this many of the newest messages. Scrolling up loads this many more, all the way back to the first one, which is kept in the vault.", 40, 5, 1000, ""),
    ("chat.notes", "chat", "Chat: notes read in full", "Best-matching notes the Reviewer is given for a /fix message. The Assistant is given none: it looks notes up with its tools.", 4, 1, 12, ""),
    ("chat.hop_notes", "chat", "Chat: notes whose links are followed", "How many of those notes have their linked notes pulled in.", 2, 0, 8, ""),
    ("chat.linked", "chat", "Chat: linked notes added", "Most linked notes added to the chat's context.", 4, 0, 20, ""),
    ("chat.note_chars", "chat", "Chat: characters read per note", "Text taken from each full note.", 1500, 300, 8000, ""),
    ("web.timeout", "chat", "Web request timeout (seconds)", "How long a web page may go without answering before the request is given up; with no limit a slow page is waited for.", 15, 1, 3600, ""),
    ("web.search_results", "chat", "Web search results per search", "How many results one web search gives the Assistant; with no limit, every result the search engine returns.", 6, 1, 20, ""),
    ("web.max_mb", "chat", "Largest web page read (MB)", "A web page bigger than this is read only up to this size, and the Assistant is told it goes on.", 2, 1, 2000, ""),
    ("history.max_mb", "chat", "History size (MB)", "The change journal behind the History page keeps this much; over it, the oldest entries are deleted first. 1024 is 1 GB. With no limit nothing is ever deleted.", 1024, 100, 10240, ""),
    ("chat.scrub", "chat", "Hide secrets in chat (1 = on)", "Replaces tokens, keys, passwords and other secret-looking text with [REDACTED] in what you type, in what the Assistant reads with its tools, and in the chat saved to the vault. 0 passes chat text exactly as written. The activity log is always redacted.", 1, 0, 1, ""),
    ("chat.fix_tries", "chat", "Tries for a /fix message", "How many times a /fix correction is tried again when the Reviewer's server fails, before the message is marked failed; with no limit it keeps trying.", 3, 1, 20, ""),
    ("chat.call_chars", "chat", "Chat: characters per tool call", "Most characters the Assistant and the Helper may write in one tool call's text, old, new, command, task or why. A bigger call is not run and is sent back with its size, so they work in small steps.", 400, 20, 5000, ""),
    ("chat.min_calls", "chat", "Chat: tool calls before an answer", "The Assistant must make at least this many tool calls in a reply before its answer is accepted. An earlier answer is not shown; it is sent back and the Assistant is told to do the work with its tools. Every call that ran counts, also one that failed or started a Helper job. 0 = no minimum.", 5, 0, 50, ""),
    ("chat.views_kept", "chat", "Chat: newest views kept per file", "While the Assistant works on a reply, only this many of its newest views of each sandbox file keep their lines. Older views of that file keep only their first line, with the file name and line numbers. This stops the same file filling its context many times over. Each drop makes the server read the prompt again from that point. -1 keeps every view; 0 is taken as 1.", 2, 1, 5, ""),
    ("chat.linked_chars", "chat", "Chat: characters read per linked note", "Text taken from each linked note.", 300, 50, 3000, ""),
    ("curator.note_chars", "cur", "Note text shown", "Characters of the note under review.", 8000, 1000, 40000, ""),
    ("curator.candidates", "cur", "Unlinked candidate notes shown", "Notes it could link to, shown with each note.", 60, 0, 300, ""),
    ("curator.linked_shown", "cur", "Linked notes shown", "Notes already linked to this one that are shown for context.", 40, 0, 200, ""),
    ("curator.source_chats", "cur", "Source chats shown", "Raw chats a note was written from that are included.", 8, 1, 30, ""),
    ("curator.facts_checked", "cur", "Facts checked per note", "Most fact lines it will judge in one note.", 25, 1, 100, ""),
    ("curator.questions_per_note", "cur", "Questions asked per note", "Most Ask cards one note can raise about its facts.", 3, 0, 20, ""),
    ("curator.links_per_note", "cur", "Links added per note", "Most links it can add to one note in one review.", 6, 0, 50, ""),
    ("curator.conflicts_per_note", "cur", "Conflicts raised per note", "Most conflicts between notes it can ask about per review.", 2, 0, 20, ""),
    ("map.links_per_call", "cur", "Map pass: links per call", "Most links accepted from one map-pass call.", 25, 0, 200, ""),
    ("map.hubs_per_call", "cur", "Map pass: hubs per call", "Most hub notes accepted from one call.", 5, 0, 30, ""),
    ("map.hub_members", "cur", "Map pass: notes per hub", "Most notes listed in one hub.", 30, 3, 100, ""),
    ("map.hub_min_members", "cur", "Map pass: smallest hub", "A group needs at least this many notes to become a hub. The map pass is told this number with each call.", 3, 2, 20, ""),
    ("map.gist_chars", "cur", "Map pass: gist length", "Characters of each note shown in the whole-vault index.", 200, 50, 1000, ""),
]
REG += [
    ("sweep.chunk_chars", "qwen", "Chunk size (characters of chat per read)", "How much of a chat the Sweeper reads at once. Parts already read keep their size; unread parts, new imports and the Queue use the new size. Bigger means fewer, larger calls and more text for the model to hold. One message up to 12,000 characters is never split.", 8000, 2000, 60000, ""),
    ("sweep.max_facts", "qwen", "Facts kept per chunk", "The most facts the code keeps from one reply. The Sweeper is told this number with each chunk.", 6, 1, 30, ""),
    ("sweep.attempts", "qwen", "Attempts per chunk before it is skipped", "How many times the Sweeper retries a reply it could not use.", 3, 1, 10, ""),
    ("agent.hop_depth", "qwen", "Inbox agent: link hops", "How many links away from a note the inbox agent looks for notes that may need to change. Replaces the value in config.yaml.", 1, 1, 3, ""),
    ("agent.max_candidates", "qwen", "Inbox agent: candidate notes per claim", "Notes the inbox agent considers for each claim. Replaces the value in config.yaml.", 4, 1, 30, ""),
    ("agent.max_tool_calls", "qwen", "Inbox agent: model calls per note", "Hard cap on model calls while handling one inbox note. Replaces the value in config.yaml.", 8, 1, 60, ""),
]
REG += [
    ("sweep.recap_chars", "qwen", "Recap length kept (characters)", "The code cuts each chunk's recap to this many characters. The Sweeper is told the matching word count with each chunk (about 7.5 characters per word, so 900 is 120 words). Raise the Reviewer's 'Recap length the gate sees' to at least this.", 900, 300, 12000, ""),
    ("sweep.overlap_chars", "qwen", "End of the previous chunk shown (characters)", "Gives the model the last part of the previous chunk, word for word, as background. 0 turns it off. Quotes must still come from the new chunk.", 0, 0, 20000, ""),
    ("turns.stale_seconds", "qwen", "Seconds before an idle server's call counts as stale", "A model's turn is held by a call that is running. If the model's server has nothing in progress for this many seconds while a call is said to be running, that call is dead (its process or connection is gone) and the turn is freed. A server that is working, however slowly, is never judged stale.", 30, 5, 3600, ""),
    ("import.max_upload_gb", "qwen", "Largest file you can upload (GB)", "The biggest chat export or file the Upload page accepts. A bigger one is refused with this limit in the message and logged.", 10, 1, 1000, ""),
    ("import.max_unzipped_gb", "qwen", "Largest export when unpacked (GB)", "An export zip whose conversations.json is bigger than this when unpacked is not imported; it is moved to the failed folder and the reason is logged. Raise it for a bigger export.", 20, 1, 1000, ""),
    ("assistant.web_calls", "chat", "Web look-ups per message", "Most web searches and pages the Assistant opens for one message, when web access is on (Settings, Chats, Web access). 0 turns the web off for it.", 4, 0, 20, ""),
    ("sandbox.output_chars", "chat", "Sandbox: characters of output returned", "Most characters of a sandbox command's output the Assistant gets back, and of a grep's matches. Of longer output it gets the end, is told the full length, and can read the whole of it from a file in its working copy.", 20000, 2000, 200000, ""),
    ("skills.chars", "chat", "Skills: characters per skill", "Most characters one skill may hold. A draft that would go past it is refused, and the Assistant is told to split the procedure into two skills.", 6000, 500, 30000, ""),
    ("memory.chars", "chat", "Memory: characters per memory", "Most characters one memory may hold. A save or change that would go past it is refused, and the Assistant is told to split it into narrower memories.", 1500, 200, 10000, ""),
    ("assistant.history", "chat", "Chats kept word for word", "When a chat's memory is compressed, this many of its newest messages stay word for word and everything older is written into that chat's one summary. 0 writes them all into the summary.", 6, 0, 30, ""),
    ("assistant.memory_words", "chat", "Chat memory size that starts compression (words)", "In a chat the Assistant sees that chat only: one summary of everything older, then the newest messages word for word. When that passes this many words, the Assistant writes the chat's oldest messages into its summary, right after a reply. It never stops a chat, it only starts the shrinking.", 20000, 1000, 500000, ""),
    ("assistant.summary_words", "chat", "Summary length (words)", "Most words in the memory the Assistant keeps of one chat: its goal, decisions, finished work, files, open items and other facts.", 1000, 100, 5000, ""),
    ("sweep.facts_context", "qwen", "Earlier facts shown", "Shows the most recent facts already recorded from earlier in this chat, so the model can spot contradictions and avoid repeating. 0 turns it off.", 0, 0, 200, ""),
]
BY = {r[0]: r for r in REG}
_cache = {"m": None, "d": {}}


def _saved():
    try:
        m = FILE.stat().st_mtime_ns
    except OSError:
        _cache.update(m=None, d={})
        return {}
    if m != _cache["m"]:
        try:
            d = json.loads(FILE.read_text())
        except (OSError, ValueError):
            d = {}
        _cache.update(m=m, d=d if isinstance(d, dict) else {})
    return _cache["d"]


OFF = -1                  # typed in a box: no limit
NO_LIMIT = 10 ** 9        # what get() returns for a cap with no limit; slices and range() take it as "all"
# Limits where "no limit" is not a huge number: what get() returns instead, and what -1 means on the page.
OFF_AS = {
    "sweep.min_quote_chars": (1, "no length minimum; a quote is still required"),
    "review.min_quote_chars": (1, "no length minimum; a quote is still required"),
    "map.hub_min_members": (1, "no minimum; a hub still needs one note"),
}
# Limits that stop a retry loop: with no limit, something the model cannot handle is retried without end.
LOOPS = ("sweep.attempts", "review.retries", "agent.max_tool_calls")


def floor(r):
    """The lowest value that can work at all: 0 where the usual range starts at 0, otherwise 1."""
    return 0 if r[5] <= 0 else 1


def value(key, saved):
    """The value code uses for what is saved: the default if nothing valid is saved, and for -1 no limit."""
    r = BY[key]
    try:
        x = int(saved.get(key))
    except (TypeError, ValueError):
        return r[4]
    if x == OFF:
        return OFF_AS.get(key, (NO_LIMIT,))[0]
    return max(x, 0)   # what you saved, even below the floor (you were warned); other negatives count as 0


def get(key):
    return value(key, _saved())


def off(key):
    """True when the limit is set to -1 (no limit)."""
    return _saved().get(key) == OFF


def listing():
    s = _saved()
    return [{"key": r[0], "model": r[1], "label": r[2], "help": r[3], "default": r[4], "lo": r[5], "hi": r[6],
             "min": floor(r), "off": OFF_AS.get(r[0], (0, "no limit"))[1], "restart": r[7], "saved": s.get(r[0])}
            for r in REG]


def token_warnings(cur=None, s=None):
    """Calls that may not fit in a model's context, for these limits and model settings (default: the saved ones).
    Only warnings: a call that does not fit fails or is cut short, and the person decides what to change."""
    out = []
    try:
        import settings
        s = s or settings.load()
    except Exception:
        return out
    cur = _saved() if cur is None else cur

    def g(k):
        return value(k, cur)

    def amount(n):   # a limit set to -1 makes the estimate meaningless; say so instead of printing it
        return "any number of tokens (a limit is set to -1)" if n >= NO_LIMIT / 100 else f"about {int(n):,} tokens"

    r, est = s["gpt"], (lambda chars: chars / 2.2)
    ctx = int(r["context"])
    need = est(g("chat.notes") * g("chat.note_chars") + g("chat.linked") * g("chat.linked_chars")) + r["max_tokens"]["chat"] + 1500
    if need > ctx:
        out.append(f"Chat could send {amount(need)} against the Reviewer's {ctx:,} context. Lower the chat note sizes or raise the context.")
    need = est(g("reviewer.note_chars")) + r["max_tokens"]["review"] + 1500
    if need > ctx:
        out.append(f"A task scan could need {amount(need)} against the Reviewer's {ctx:,} context. Lower the summary size.")
    need = est(9000 + g("files.excerpt_chars")) + r["max_tokens"]["review"] + 1500
    if need > ctx:
        out.append(f"A file check could need {amount(need)} against the Reviewer's {ctx:,} context. Lower the chat text per call.")
    q = s["qwen"]
    one = (g("sweep.chunk_chars") + g("sweep.recap_chars") + g("sweep.overlap_chars")) / 2.2 + g("sweep.facts_context") * 70 + q["max_tokens"]["sweep"] + 1500
    if one > int(q["context"]):
        out.append(f"One Sweeper call could need {amount(one)} (chunk text, the answer limit and the prompt) against the Sweeper's {int(q['context']):,} context. Lower the chunk size or the sweep token limit, or raise the context.")
    elif one * int(q["parallel"]) > int(q["context"]):
        out.append(f"The Sweeper has {q['parallel']} slots sharing {int(q['context']):,} tokens, and {q['parallel']} full-size calls at once could need about {int(one * q['parallel']):,}. That's only if they all run to their limits.")
    return out


def save(values, dry=False):
    """Save the changed values (dry: only check). A blank or default value is removed. Returns (services that must
    restart, warnings): a changed value outside its usual range or below the floor, and calls that this save makes too
    big for a model's context (an older one does not come back every time; token_warnings lists them all)."""
    cur, changed, warn = dict(_saved()), [], []
    before = set(token_warnings(cur))
    for k, v in (values or {}).items():
        r = BY.get(k)
        if r is None:
            raise ValueError("unknown setting " + str(k))
        new = None
        if v is not None and str(v).strip() != "":
            x = int(float(v))
            if x == OFF:
                if k in LOOPS and x != cur.get(k):
                    warn.append(f"{r[2]}: with no limit, something the model cannot handle is retried without end.")
            elif x < floor(r):   # saved anyway: never refused, only warned
                if x != cur.get(k):
                    warn.append(f"{r[2]}: {x:,} is below {floor(r)}, the lowest that works as intended"
                                + (" (negative values other than -1 count as 0)" if x < 0 else "")
                                + (". With 0, nothing gets done for this step." if floor(r) == 1 and x <= 0 else "."))
            elif not r[5] <= x <= r[6] and x != cur.get(k):
                warn.append(f"{r[2]}: {x:,} is outside the usual {r[5]:,} to {r[6]:,}.")
            new = None if x == r[4] else x
        old = cur.get(k)
        if new is None:
            cur.pop(k, None)
        else:
            cur[k] = new
        if old != new:
            changed.append(k)
    if dry:
        return [], warn + [x for x in token_warnings(cur) if x not in before]
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(cur, indent=1, sort_keys=True))
    os.replace(tmp, FILE)
    return (sorted({u.strip() for k in changed for u in BY[k][7].split(",") if u.strip()}),
            warn + [x for x in token_warnings(cur) if x not in before])
