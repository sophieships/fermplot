# Security Policy

## Supported Versions

Security fixes go to the `main` branch, to the next release and to the hosted alpha at
alpha.fermplot.com. There are no release branches, so an older release gets no fix
([docs/ops/releases.md](docs/ops/releases.md)).

| Version            | Supported          |
| ------------------ | ------------------ |
| The latest release | :white_check_mark: |
| `main`             | :white_check_mark: |
| alpha.fermplot.com | :white_check_mark: |
| Older releases     | :x:                |

## Reporting a Vulnerability

Please do not report security vulnerabilities through public GitHub issues, pull
requests or discussions.

Report them through GitHub's private vulnerability reporting instead: open the
**Security** tab of this repository and click **Report a vulnerability**. If you cannot
use GitHub's form, email sophie@fermplot.com.

You should receive a response within 7 days. If the issue is confirmed, a fix will go to
`main`, the next release and alpha.fermplot.com as soon as possible, and you will be
credited in the advisory unless you prefer not to be.

Please include:

- the type of issue and its impact
- steps to reproduce it, or a proof of concept
- the version, commit or page you tested

Where you can, test against a local copy (see the [README](README.md)). On
alpha.fermplot.com, do not access or change data that is not yours. Do not run automated
scanners or load tests against it.

### Out of scope

- Denial-of-service attacks, including high-volume traffic against alpha.fermplot.com
- Social engineering or phishing
- Vulnerabilities in third-party dependencies that do not affect fermPlot (please report
  these to the upstream project)
- Reports from automated scanners without a demonstrated impact
