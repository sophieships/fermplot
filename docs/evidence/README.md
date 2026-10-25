# Evidence

Dated measurements that architecture decisions and contracts cite. A file here is a record
of one day: it names the commit it measured, the host, and the command or query where one
exists, so that the measurement can be repeated or its absence seen.

Rules:

- A file is written once and never edited. A new measurement is a new file with a new
  date, even when it repeats an old one.
- A living document (`docs/architecture.md`, a contract, an ADR) cites a file here by
  path and does not copy its numbers. The number then has one place to be right.
- Nothing here is loaded by an agent unless a document points at it. Keep `AGENTS.md`
  free of these paths.
- Performance measurements made before this directory existed live in
  `docs/performance/` and stay there.
- Each file opens with what it measured, so list the directory rather than keeping an
  index here.
