# Model groups and priority

[← Index](index.md) · [README](../README.md)

Which models may work at the same time, how the turn manager passes turns between them, and the two controls on each model card.

By default **one model works at a time** and the others take turns: a call for a model that is not working waits, and the
model gets its turn when the one that has it is idle. The local model servers are therefore not started at boot; the turn
manager (in the web service) starts and stops them.

Under **Settings → Model groups**, a group is a list of models that are allowed to work at the same time, wherever they
run: **Add group** and tick them. A model can be in several groups. The models working at one time must all be in one
group, so models that no group lists together take turns, even on different machines.

Each piece of hardware (this server's CPU, this server's GPU, each external server on the Servers card) also has a
number: the most models that may work on it at once (default 1). Groups never raise it: two grouped models on a server
set to 1 still take turns there.

The same card has the **priority** list: drag the models into the order of the queue. When several wait to work, the
first in the list goes first. Priority never takes the turn from a model that is working.

- **Each model's card has two separate controls.** The **slider** (on or off) says whether the model takes part in the
  turns: off stops its server and it takes no turns, its calls wait until you turn it on; on lets the manager load it when it has
  work and its turn comes. **Hold to load / Hold to unload** starts or stops that server right now, ignoring every rule, and
  does not change the slider. With the slider on, the manager may undo a hand load or unload the next time it has a load or
  unload to do for a turn; with the slider off it never touches that model, so a model you turned off is yours to load and
  unload by hand for testing.
- **Memory.** Models that take turns on the same hardware are not all kept loaded: a model waiting for its turn is unloaded,
  and so is any server that does not belong with the ones working, whenever a turn changes hands. The one exception is two
  local models that run the same model file with the same settings: both stay loaded and swap turns, which costs nothing.
- **How a turn passes:** a model that still has work keeps its turn for at least the minutes set on that page
  (default 10), and always until its running call finishes; then the waiting model that is first in the priority list
  is loaded. A model that has had nothing to do for half a minute gives way at once. A model in the middle of an
  Assistant task (between its tool calls) is not given away.
- **The Curator** asks for its turn when the other local models have nothing to do, and gives it back when one wants
  to run.
- **Updating from an earlier version:** the servers that are running are kept as they are until another model needs
  its turn. After that, unless you made a group, the Sweeper and Reviewer no longer run together on one machine: add a
  group with both if your memory allows it.

