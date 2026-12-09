# Security policy

## Supported versions

| Version            | Supported          |
| ------------------ | ------------------ |
| The latest release | :white_check_mark: |
| `main`             | :white_check_mark: |
| alpha.fermplot.com | :white_check_mark: |
| Older releases     | :x:                |

A security fix goes to `main`, to the next release and to alpha.fermplot.com. There are
no release branches, so an older release gets no fix
([docs/ops/releases.md](docs/ops/releases.md)).

## Report a vulnerability

Do not report a vulnerability in a public issue, pull request or discussion.

1. Open the **Security** tab of this repository.
2. Click **Report a vulnerability**.
3. Give this information:
   - the type of problem and its effect
   - the steps that show the problem, or a proof of concept
   - the release, commit or page that you tested

If you cannot use the GitHub form, send an email to sophie@fermplot.com.

## After you report

- The maintainer answers in 7 days or less.
- When the maintainer confirms the problem, the maintainer makes a fix as soon as
  possible. The fix goes to each supported version.
- The advisory names you as the reporter. If you do not want this, say so in your report.

## Rules for testing

- Test on a local copy when you can. The [README](README.md) says how to start one.
- On alpha.fermplot.com, do not read or change data that is not yours.
- Do not run automated scanners or load tests against alpha.fermplot.com.

## Out of scope

- Denial-of-service attacks, including high-volume traffic against alpha.fermplot.com
- Social engineering or phishing
- Vulnerabilities in third-party dependencies that do not affect fermPlot. Report these
  to the project that makes the dependency.
- Reports from automated scanners that do not show an effect
