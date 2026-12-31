# Decision record for seed trains

We use directed inoculation links between runs. A flask, a seed vessel and a production
vessel are three runs with two links. Each vessel keeps its own clock and readings.
Compare and experiments still use individual runs. There is no continuous train clock.

A link records the source, recipient and any known transfer instant (with UTC offset)
and volume in mL. The seed train shows the run's existing strain. An unrecorded vial or
bank can be named with a lot and passage. The seed source filter matches the direct
source run or the same bank name and lot. Passage describes the transfer.
These records do not set an event time or change calculations or replicate assignments.

PostgreSQL checks both ends against the workspace and rejects cycles. Archiving keeps
links readable. Restore archived stages before editing their links. Both run and
workspace bundles carry direct links in each linked run's `run.json`, restricted to
runs the reader may export.

The Runs CSV includes a Seed links column when any exported run has a link. To enter
several transfers at once, open **Seed train → Paste links**. Paste up to 200 rows
without headers. The first two columns are source and recipient run names or IDs.
Optional columns hold mL and an ISO timestamp with offset. Use a unique ID prefix of
at least eight characters to distinguish duplicate run names.
A refused batch leaves all links unchanged.

Repeated transfers between the same two runs have distinct timestamps. Without a
timestamp, only one transfer between those runs can be recorded. Pasting the same
log again skips identical entries and counts new links. Correct conflicting volumes,
repeated rows and any loops before retrying. Use a dot or comma for decimals and omit
thousands separators. If a value such as `1.500` has two readings, write `1.5` or `1500`.

The source filters list all direct sources in label order. Banks with the same name
and no lot share the label “lot not recorded.” The workspace verifier checks that
every linked run has a directory in the bundle.
