# Run fermPlot in your lab

Use Linux or macOS (amd64 or arm64), Bash, curl, [Docker Engine 28+](https://docs.docker.com/engine/network/port-publishing/)
and Compose 2.25+. Give Docker 4 GB RAM. Leave 8 GiB free on the host and Docker
disks, plus room for uploads and backups. Windows is untested. The intended route
is Bash in [WSL 2 with Docker Desktop integration](https://docs.docker.com/desktop/features/wsl/).

## Install and sign in

In an empty private directory on local disk, run

```sh
curl -fsSL https://raw.githubusercontent.com/sophieships/fermplot/main/scripts/ops/fermplot -o fermplot && bash fermplot install
```

Fresh installations require generation 4 or later. If none is published, wait for
the next release. If the port is busy, retry with `bash fermplot install 8081`.
If Docker has no free networks, pick an unused private subnet with
`FERMPLOT_SUBNET=10.90.5.0/24 bash fermplot install`. Upgrades and restores reuse
it. Set the same variable on restore to choose another subnet.

Run `bash fermplot admin` and enter an email and password (at least 12 characters).
Use Chrome or Firefox at **http://localhost:8080**. Older Safari versions can reject
secure cookies here. There is no default account. Mail is off. Send invitations privately.
Keep using this directory. Protect `.fermplot` like a password.

New installations can save comparisons and publish reports within the workspace.
With at least 3 GiB free, setup allows 2 GiB of calculation evidence and leaves
1 GiB free on the upload volume. Otherwise it prints the commands for setting a
smaller allowance. Open **Metrics** to check approvals. When adding a metric, select its
default unit, save it, then review the unit and missing-unit choice before approving
it for all workspaces. [Upgrade policy](ops/scientific-readiness.md#first-install-and-upgrades).

## Connect from the bench

**Lab HTTPS** requires OpenSSL. Ask IT to filter TCP 8443 outside the computer.
[Docker can bypass ufw](https://docs.docker.com/engine/network/packet-filtering-firewalls/#docker-and-ufw).
Run `bash fermplot share 192.168.1.20` with the lab interface's IPv4 address.
A hostname such as `lab-pc.local` listens on all IPv4 interfaces.
On Docker Desktop for Mac, the audit log showed the same gateway address for
two test clients on a separate Docker network.

Give colleagues the printed URL and SHA-256 fingerprint through a trusted channel.
The browser warns because the certificate was issued locally. Accept it only if
the fingerprint matches. Repeat the command annually or after an address change
and distribute the new fingerprint. Use `bash fermplot share off` to stop sharing.

**Your own TLS proxy** can forward to `127.0.0.1:8080` with sharing off. Overwrite
`X-Real-IP` with the client address. Set `PUBLIC_APP_URL` to the external HTTPS origin
without a trailing slash in the file shown by `echo ".fermplot/$(cat .fermplot/current)/settings"`.
Run `bash fermplot install`.

**Without HTTPS**, run `ssh -N -L 8080:127.0.0.1:8080 user@server` on the other
computer, using your chosen port throughout. Open http://localhost:8080 there.

## Maintenance

Let jobs finish before downtime. If a command was interrupted or the computer
restarted, run `bash fermplot install`.

- `bash fermplot backup` saves the database, files and release information.
  Copy the printed directory to secure off-site storage.
- `bash fermplot uninstall` stops the site and keeps settings and Docker volumes.
  Avoid volume pruning. Reconnect with `bash fermplot install`.
- Before restoring, stop the old site with `bash fermplot uninstall`. In a new
  directory containing only a copy of `fermplot`, run
  `bash fermplot restore /path/to/backup 8081` with a trusted backup. Restore
  starts locally. Run `bash fermplot share` with the current address to share again.
- `bash fermplot upgrade` pulls, backs up, migrates and checks a private copy.
  Failed checks restart the original. Old volumes remain.

**Migration policy.** Preserve lab data from the first dataset. Upgrade within one
generation. Source release v0.5.0 and image `sha-b31202797` use generation 3.
Generation 4 retired Effects level sensitivity. Migration 0187 requires acquisition
identity and response evidence older records can lack. Start generation 4 fresh
at schema 0187 or later, reimport original files and keep the old site for history.

[Ask for help](https://github.com/sophieships/fermplot/issues/new) with the error and
Docker version. Omit lab data, credentials and settings.
