# Cold-agent navigation benchmark on the run slice, 2026-10-24

A **cold agent** is a model with no memory of the repository. One agent (Opus, effort
medium) per arm per question. **Turns** = tool calls + files opened, self-reported.
Correctness was judged against each arm's own source. The old arm is the slice base
`ec08db56`. The new arm is the slice branch that merged as PR #1485, measured at
`f3ed5e77`; the third arm adds `docs/agents/write-path.md` at `6f567065`.

## Question 1: rename a run

"A scientist renames a run from the run detail page. Which frontend hook or function sends
the request, which backend function performs the write, and what, if anything, prevents a
retried request from being applied twice?"

| arm | correct | tool calls | files | turns |
|---|---|---|---|---|
| old | yes | 7 | 7 | 14 |
| new | yes | 16 | 13 | 29 |
| new with the write-path document | yes | 14 | 11 | 25 |

The old arm answered that nothing deduplicates a retry, which was true. The new arm named
the hook, the key store, the route, the runner and the receipt row, which is the correct
five-step answer, and the handler between them. With the document present the agent did not open it; it
was reachable only through the `AGENTS.md` pointer, which a question about a rename did
not trigger.

## Question 2: a new write handler

"A new write handler must take the workspace advisory lock and record a receipt. Which
function does a handler call, and which function computes the lock key?"

| arm | correct | tool calls | files | turns |
|---|---|---|---|---|
| old | yes | 2 | 3 | 5 |
| new | yes | 3 | 4 | 7 |
| new with the write-path document | yes | 3 | 3 | 6 |

Both arms name `run_scoped_command` and `advisory_lock_key`. `AGENTS.md` names the entry
point in both trees, which is why both finish in under ten turns.

Reading: the new tree costs twice the turns on question S because the correct answer has
five layers where the old tree's answer was "nothing". The guarantee is now discoverable,
and discovering it is a thirteen-file walk. The pointer to the write-path document fires for
a question that uses the runner's own words and not for a product question.
