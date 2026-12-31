# The Assistant

[← Index](index.md) · [README](../README.md)

What the Assistant is, what it may see and do, its sandbox, Git servers, and how a chat is remembered over time.

## Getting started

A fourth model you chat with. On its card on the Settings page, choose a model (local) or an external server. Like the other
models it works when its slider is on or its server is up; there is no other switch. Plain chat messages then go to it;
`/fix` corrections stay with the Reviewer. Your chat is also saved as a conversation, one file a day under `raw/conversations`
in the same format as an imported chat, so the Sweeper reads it and the notes can find it. While it is not available your message waits for it; nothing else answers in its place.

## What it can see and do

- **Images and files:** the **+** beside Send offers Upload an image, Take a picture and Upload a file. A text or code file is read
  into your message whole, and a copy is kept in the vault under `raw/files`. An image reaches the model only when its server
  can look at images; otherwise the two image items are greyed out. For images, pick a vision model and keep its vision file
  (`mmproj-….gguf`, from the same Hugging Face page) in the same models folder. Then tick **Images** under the Assistant's
  **Server and where it runs** and press Apply all: the server is started with that file (it uses about 0.5 to 1.5 GB more
  memory, so it is off by default). The file is found next to the model by its name, or by the name inside it; with
  several, the F16 one. The status line under the tick says whether the server reports vision.
- **It looks things up itself:** it gets your message and nothing else, and uses its tools for the rest: all vault
  notes and raw chats, and the agent's own state and logs. There, files named like keys, tokens, passwords or env
  files, and everything in `/etc/memory-agent`, are never readable, and every result is scrubbed. Code it reads in
  its sandbox.

## Working on files in the sandbox

- **The code sandbox:** every Git server the Assistant has a token for is a private working copy that only it
  changes (under the state folder, in `sandbox/`). It has editor tools there (`list`, `grep`, `view`, `create`,
  `replace`, `insert`, `delete`, `rename`, `status`, `reset`) and `run`, which runs a shell command in the working
  copy so it can test what it wrote. A command runs under bubblewrap as an unprivileged user: it sees the working
  copy, that copy's own virtualenv and the system's programs (read only), and nothing else, not your vault, tokens
  or the agent's code. Git commands do not work there (the copy has no `.git`). Nothing stops a command by a timer;
  while one runs, the chat shows the command and for how long.
- **It asks before it removes its work:** `delete`, and `reset` when it would throw changes away, show a card under
  the message in the chat with the files and the Assistant's reason, and **Allow** or **Deny**. It waits for your
  answer, and nothing is removed unless you allow it. A deny tells it to fix the lines that are wrong instead. Shell
  commands run with `run` are not checked.
- **It must look before each change:** a change to a file is refused unless the Assistant viewed the lines it changes
  after the file last changed. `grep` does not count, and its own changes do not count as viewing, so it views the
  file again between changes.
- **Stop answer:** while a message is being answered, **Stop answer** shows at the top right of the message box. It ends the answer, and any
  command that is running; the message is marked Stopped and has **Send again**. What the Assistant had already
  changed in the sandbox or in your notes stays.
- **The sandbox has limited internet, only to hosts you allow:** a command can only reach http and https hosts
  through the agent's own proxy. Hosts the Assistant names for a command are asked under the message in the chat
  before it starts, with the exact command and the hosts, and **Allow once**, **Always allow these hosts** or
  **Deny**. A host the command reaches while it runs, without it having been allowed, is asked the same way there
  and then: that connection waits for your answer, and the chat asks you to stay on the page until the command
  finishes (some programs, pip among them, give up after about 15 seconds). Allow once lasts the rest of that
  answer. No question has a time limit, and the Assistant answers nothing else meanwhile. The Assistant is told
  which hosts were allowed, denied, not answered in time or allowed too late. An address on your own network is treated
  like any other host, and is marked as such when you are asked. The hosts you always allow are listed, and can be
  removed or added, under Settings → Chats → Sandbox internet.
- **Changing files in a Git repository, under your supervision:** when a change is finished the Assistant proposes
  the files it names. Each file, changed, new or deleted, waits on your Ask page as its own card, which shows exactly
  which repository (name, address, branch) and file, a summary, and the diff line by line. A file has one change
  waiting at a time: another proposal for that file is refused until you approve or reject it. On a Git server
  marked **read and write**, **Approve and commit** commits exactly that change to that one file and pushes it (as
  the bot named in `config.yaml`), using the Assistant's token for that server (or another model's, if it has none).
  Nothing is ever merged: a file the Assistant has not touched follows the repository; a file changed both in the
  sandbox and in the repository is refused until the Assistant takes the repository's version and makes its change
  again; and if the file changed after the card was made, approving commits nothing and a card says so. On a
  **read only** server nothing is queued or asked: the Assistant shows you the change in its answer, for you to
  apply, and says to set the server to read and write if you want it pushed. Under its answer, the files it read
  show as one line ("Notes used: N notes") with **See more**. Every commit is an ordinary commit in the repository's
  history, so it can be reverted.

## Replies and steps

- **Its replies are JSON and nothing else:** a reply is one answer, or exactly one tool call. A reply with anything
  outside the JSON (a sentence before a tool call, a code fence, plain text), broken JSON, or more than one tool call is
  not used and not shown: it is sent back to the Assistant saying exactly what is wrong (the text it put outside the
  JSON, or the line, column and character where the JSON breaks), as often as it takes, and the log records each time.
  Everything the app sends the Assistant starts with `HANDLER`, so it never mistakes it for you. Reasoning inside
  `<think>` tags is allowed.
- **It works in small steps:** the text it writes in one tool call (a file's text, the text to replace, a command) can be
  at most 400 characters (**Chat: characters per tool call** in Settings → Chats → Notes and messages). A bigger call is not run and is sent
  back with its size and what to do instead. A call that just failed, sent again unchanged, is not run again: it gets
  the same reason back.

## While a chat runs

- **Each chat has a to-do list:** the Assistant adds the steps of a longer task and ticks each off when it is done; the
  steps not done yet are shown to it after every message it is sent, also in later messages of that chat. **To-do** in
  the top bar of the Chat page opens the list from the right: you can add steps, tick them off, delete them, and mark
  a step **Required**. While a required step is not done, the Assistant's answer is sent back to it. It can still tick a
  step off itself, so this is a reminder, not a lock. The list is deleted with the chat.
- **It keeps trying:** if its server drops the connection, cannot be reached or answers with a server error, the Assistant
  tries the same step again (after 5 seconds, then 10, 20, 40, and every minute) for as long as its switch is on, and
  the chat shows what is happening under your message. What it had found so far is kept. A request the server refuses
  (for example one that is too big) is not repeated; that fails with the server's reason.
- **Its memory of a chat:** with every message the Assistant sees that chat only, never another chat's: one summary of
  everything older (the goal, what was decided, what was done, the files, what is still open, other facts), then the
  newest messages word for word. With each earlier reply it also sees what it did for that reply, one line per tool
  call (which file it viewed or changed, which command it ran and its exit code); the code writes those lines, not
  the model. Every chat is measured and compressed on its own. When one passes **Chat memory size that starts
  compression** (20,000 words by default), its oldest messages are written into its summary in one call, right after
  a reply, until only **Chats kept word for word** (6) are left. A message you send meanwhile cancels that call and is
  answered first. The summary has a fixed format that the code checks; an answer that does not fit is sent back with
  the reason. Nothing is written to the vault for this: the whole chat is already in `raw/conversations`. (Earlier
  versions kept one short summary per message and moved the oldest to `raw/chat-summaries/`; those notes stay, and a
  chat that still has such summaries takes them into its summary at its next compression.) Nothing stops a chat: the
  size only starts the shrinking. The summary is asked to stay under **Summary length** (1,000 words). If a summary cannot be written, an
  Ask card says why and offers **Try again**. Above the message box, on the left, one line shows the chat's summary
  and its whole memory in words against that size ("Summary 640 words · chat memory 5,200 of 20,000 words").
  **Compress the chat memory now**, on the Chats card under Settings (Memory and compression), runs a compression as
  soon as no message is being answered, exactly as if the size had been passed.
- **Updated files:** when a chat says a file was updated, the Sweeper looks for that file in your Git servers (read only; it needs a Sweeper token under
  Settings → Git servers), checks the commits made after the chat, and if one makes the update the chat describes and the Reviewer agrees, writes a note of
  type `updated-file` under `files/updated/`: the file as of that commit, the git diff, and links to the chat, the saved original and the commit. The look-up
  for one chat stops after **File look-up time per chat** (60 s). Nothing here pushes to Git.

## Notes, the web and Git servers

- **Local notes:** the Assistant has `write_note`, `edit_note` and `move_note` for notes in your vault (never Git; `raw/` is refused).
  `write_note` only creates new notes: it is refused for a note that already exists, which changes only with `edit_note`. They
  happen at once, and an Ask card shows the diff with **OK** (keep) and **Undo** (restore; refused if the note changed again since). Files in a Git server it changes in its sandbox (above), which still waits for your approval.
- **The web (Settings → Chats → Web access, off by default):** when on, the Assistant can search the web (DuckDuckGo, or your
  own SearXNG) and read pages (its prompt says to try the vault and your Git servers first, but nothing enforces it), and
  only a few look-ups per message (a limit on its card). Under its reply, one line says "Used the web: N searches,
  N pages" with **See more** for every query and page; the reply itself names its sources. This container makes the
  requests: pages on your own network, this machine and link-local addresses are refused (also after a redirect),
  no cookies or keys are sent, and page text is treated as untrusted. The Sweeper, Reviewer and Curator have no tools
  that could use the web.
- **Git servers** (Settings): add each repository with a name, what it is for, its HTTPS address, read only or
  read and write, and a token per model. A model without a token cannot read it. Tokens are stored root-only in
  `/etc/memory-agent/git/` and are never shown again or sent to a model. Nothing is pushed except a change you
  approved on an Ask card, and only to a server marked read and write.

## Using the Assistant from a terminal (CLI)
Chat with the Assistant from a terminal on your own devices, with a shell it can use there. Install it with one line:
```
curl -fsSL https://raw.githubusercontent.com/Brooklyn377/Memory-Vault/main/cli/install.sh | bash
```
Then run `vault`. It asks for the server's address and your login once. Commands on the allow list run at once; anything else waits for you to allow or deny it. Type /help for the commands.

