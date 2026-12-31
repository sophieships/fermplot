# Run fermPlot in your lab

Use Linux or macOS (amd64 or arm64), Bash, curl, Docker Engine 25+ and Compose 2.25+
(included in Docker Desktop). Give Docker 4 GB RAM. Leave 8 GiB free on each disk
(host and Docker), plus room for uploads and backups.

Fresh installations require a published generation 4 image or later. If none is
available yet, wait for the next release. Older backups can still be restored.

## Install and sign in

In an empty private directory on local disk, run

```sh
curl -fsSL https://raw.githubusercontent.com/sophieships/fermplot/main/scripts/ops/fermplot -o fermplot && bash fermplot install
```

Run `bash fermplot admin` and enter an email and password (at least 12 characters).
Use Chrome or Firefox at **http://localhost:8080**. Older Safari versions can reject
secure cookies here. There is no default account. Mail is off. Send invitations privately.

If the port is busy, retry with `bash fermplot install 8081`. If Docker has no free
networks, choose an unused private subnet with
`FERMPLOT_SUBNET=10.90.5.0/24 bash fermplot install`. Upgrades and restores reuse it.
Set the same variable on restore to choose another subnet.

Keep using this directory. Docker volumes hold the database and files. Keep
`.fermplot` private. It holds the generated passwords, signing key and backups.

## Connect from the bench

**Lab HTTPS** requires OpenSSL. Run `bash fermplot share lab-pc.local` with a name
the lab computers can resolve, or substitute the server's LAN IPv4 address.
A name listens on all IPv4 interfaces. Restrict TCP 8443 to the lab network.
Give colleagues the printed URL and SHA-256 fingerprint through a trusted channel.
The browser warns because the certificate was issued locally. View the certificate
and accept it only if the fingerprint matches. Repeat the command annually to issue
a new certificate and share the new fingerprint. Use `bash fermplot share off` for
local access only.

**Without HTTPS**, leave sharing off and run
`ssh -N -L 8080:127.0.0.1:8080 user@server` on the other computer. Use the chosen
port throughout and open http://localhost:8080. If using your own TLS proxy, overwrite
`X-Real-IP` with the actual client address for rate limits and audit logs.

## Maintenance

Let jobs finish first. These commands interrupt access. If a command was interrupted
or the computer restarted, run `bash fermplot install`.

- `bash fermplot backup` saves PostgreSQL, files, release information and any sharing
  certificate and private key. Copy the whole printed directory to secure off-site storage.
- `bash fermplot restore /path/to/backup 8081` restores a trusted backup in a new
  directory containing only a copy of `fermplot`. Stop the old site with `bash fermplot uninstall`, which keeps its data. Sharing
  resumes on 8443. If the address changed, run `bash fermplot share` with the new one.
- `bash fermplot upgrade` pulls, backs up, migrates and checks a private copy before
  switching. Failed migration or validation restarts the original. Old volumes remain.
- `bash fermplot uninstall` keeps settings and volumes. Avoid Docker volume pruning.
  Reconnect with `bash fermplot install`.

**Migration policy.** Migrations must preserve lab data from the first dataset.
Upgrades require matching generations. Source release v0.5.0 and image
`sha-b31202797` use generation 3. Generation 4 retired Effects level sensitivity.
Migration 0187 requires acquisition identity and response evidence older records
can lack. Start generation 4 fresh at schema 0187 or later, reimport original files
and keep the previous installation for history.

[Ask for help](https://github.com/sophieships/fermplot/issues/new) with the error and
Docker version. Omit lab data, credentials and settings.
