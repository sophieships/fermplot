# Open a run in Chromium

Run `make perf-smoke` on a quiet machine with uv, Bun, Node and PostgreSQL 16 server
tools on `PATH`. For Homebrew use `PATH="$(brew --prefix postgresql@16)/bin:$PATH" make perf-smoke`.
Use a clean checkout without frontend environment files.

The target installs Chromium, builds the frontend and starts the browser journey's JWT
API and worker. It creates both guarded database URLs from a private PostgreSQL cluster
on a random loopback port and removes the cluster on exit.

The worker ingests 12 five-reading CSVs. Each fresh browser context opens another run
to load the chart code, returns to the list and waits for all 12 trends. The timer
starts on the click that opens the uncached target. Chromium must draw the expected line
and show the correct reading after a pointer move. Timing ends one frame after the hover
card appears and includes the cost of driving the pointer. Only the warm-up records
Chromium paint and frame events.

Each of three rounds shuffles four cases three times with seed 920 and compares their
median times. The unchanged copy should match the reference. The server and drawing
controls should each add 300 ms to the total and their own stage, leaving the other
stage stable. Each round allows the larger of 50 ms or 5% of the reference total.
Timing results are advisory. A separate check swaps in another run's readings after
decoding and requires both the line and the hover check to fail.

`frontend/test-results/open-run/pilot.json` holds the pairs, observations and request
waterfalls in milliseconds. Request times start at the click and can overlap.
`app` measures server time through response headers. In the paired table `app` is the
change in this duration for the data request. `afterData` is the change in time from
the end of that response to the first frame after the curve appears. The next execution
replaces the results and both diagnostic screenshots.
