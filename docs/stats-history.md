# Stats and History

[← Index](index.md) · [README](../README.md)

What the Stats page shows, and everything the History tab records from the agent logs.

## Stats
The **Stats** page (in the menu) shows memory per device as bars: this server's memory (each model loaded here, the rest, the file cache, free), and for each machine with a model runner its memory, each graphics card's memory (with the system RAM the card uses, GTT, which grows when the card's own memory is full). It also shows whether each runner is up to date, and the last server change. It only reads; nothing there changes a setting. It refreshes every 5 seconds while it is open.
## History: what happened behind the scenes
The **History** tab lists everything the models and you did, newest first, from the agent's logs. Filter by who did it
(Sweeper, Reviewer, Curator, Assistant, you, system) and by kind. Besides the vault work, it shows:
- **Assistant tools** and **Websites**: every look-up the Assistant made (search, open a file, Git repositories, web
  searches and the pages it opened), with what it asked for and a short start of what came back; its answers, with the
  full reply inside; the changes it drafted or proposed.
- **Vault changes**: every note created, changed or deleted, with **every changed line** (nothing is cut). The name on a
  change comes from whoever wrote it: the Assistant's note tools and your Undo say so (`actors.py`); anything else is
  guessed from where the file is (a note under `entities/` is labeled the Sweeper). The journal is a rolling record in files
  of about 4 MB: once it is over **History size (MB)** (Settings > Chats, default 1024), the oldest file is deleted as new
  entries come in, so it stays within that size give or take one file. -1 keeps everything. The tab shows every
  entry still on record, 50 rows at a time (**Load older**).
- **Git servers**: every pull and every commit.
- **Turns**: every time a model got its turn or gave it up, and why a model had to wait.
- **Settings**: model downloads (here and on a server), servers saved, groups saved, models loaded or stopped by you.
- **Model calls** (off until you tick it): every call to a model.
