# Open a run in Chromium

Run `make perf-smoke` on a quiet machine with uv, Bun, Node and PostgreSQL 16 server
tools on `PATH`. For Homebrew use `PATH="$(brew --prefix postgresql@16)/bin:$PATH" make perf-smoke`.
Use a clean checkout without frontend environment files.

The target installs Chromium, builds the frontend and starts the browser journey's JWT
API and worker. It creates both guarded database URLs from a private PostgreSQL cluster
on a random loopback port and removes the cluster on exit.

The `open-run-v2` workload uses 12 five-reading CSVs ingested by the worker. Each fresh
browser context opens another run to load the chart code, returns to the list and waits for
all 12 trends. The timer starts on the click that opens the uncached target. Chromium marks
the end of the first series stroke and the next animation frame. Playwright moves the
pointer to the canvas center. Chromium marks the pointer event, the first visible reading
and the next animation frame, which ends the timer. Frames estimate presentation. Only the
warm-up records Chromium paint and frame events.

After timing, the pilot checks the canvas pixels against the expected curve and verifies
the hover reading at 2.0 h. A separate check substitutes another run's readings after
decoding the correct response. Both the curve and the hover check must reject the result.

Each of three rounds shuffles four cases three times with seed 920 and compares their
median times. The unchanged copy should match the reference. The server control waits
300 ms before sending the data response headers so the handler still runs alongside the
other requests. The drawing control blocks the browser for 300 ms before the series stroke.
Each delay should add 300 ms to the total and its own stage, leaving the other stage stable.
Each round allows the larger of 50 ms or 5% of the reference total. The pilot checks
that drawing follows decoding and that each delay ran. A timing miss produces an
advisory `inconclusive` result even when every functional check passes. Individual
clicks can vary more than the round medians. This small workload tests sensitivity
to a 300 ms delay and does not establish a release threshold.

`frontend/open-run-results/pilot.json` holds the observations, request waterfalls and
paired results in milliseconds. Request times start at the click and can overlap. The table
shows changes in round medians. Each pair also records differences for individual repeats
in `repeats`. Only `change`, `app` and `afterData` enter the tolerance check.

| Column | Interval |
| --- | --- |
| `change` | Click to hover frame, including pointer automation |
| `detail` | Server time through run detail response headers |
| `app` | Server time through data response headers, including any injected delay |
| `afterData` | End of data response to plot frame |
| `frameToPointer` | Plot frame to pointer dispatch, including driver and browser scheduling |
| `pointerToCard` | Pointer dispatch to visible reading |

The next execution replaces the results and both diagnostic screenshots.
