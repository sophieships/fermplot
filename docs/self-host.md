# Run fermPlot in your lab

Use a Linux or Mac computer (amd64 or arm64) with Bash, curl, Docker Engine 25+ and
Compose 2.25+ (included with Docker Desktop). Give Docker 4 GB RAM and leave at least
8 GiB free on both the host and Docker disks, plus space for uploads and backups.

Fresh installations require a published generation 4 image or later. If none is
available yet, wait for the next release. Older backups can still be restored.

## Install and sign in

In an empty, private directory on local disk, run this command. Keep using that directory.

```sh
curl -fsSL https://raw.githubusercontent.com/sophieships/fermplot/main/scripts/ops/fermplot -o fermplot && bash fermplot install
```

Run `bash fermplot admin` in a terminal and enter an email and a new password (12 or
more characters). Sign in with Chrome or Firefox at **http://localhost:8080**.
Older Safari versions may reject secure cookies here. There is no default account.
Mail is off. Send invitation links privately.

If the port is busy, retry with `bash fermplot install 8081`. If Docker has no free
networks, pick an unused private /24 and run
`FERMPLOT_SUBNET=10.90.5.0/24 bash fermplot install`. Upgrades and restores reuse
it. Set the same variable on restore to choose another subnet.

The installer downloads matching published images and Compose files. PostgreSQL and
files live in Docker volumes. Keep `.fermplot` private. It contains the generated
database passwords and session key. Repeating `bash fermplot install` reuses them.

## Let colleagues connect

- **Without HTTPS**, keep the loopback binding. On each colleague's computer run
  `ssh -N -L 8080:127.0.0.1:8080 user@server` with their SSH login and the server's
  address. Open http://localhost:8080 there. Use the chosen port throughout. Direct
  HTTP to the server's IP cannot carry secure sign-in cookies.
- **With HTTPS**, point a lab DNS name at the server. On that server configure a TLS
  reverse proxy with a trusted certificate, forwarding to `127.0.0.1:8080`. Set
  `PUBLIC_APP_URL` in the file shown by `echo ".fermplot/$(cat .fermplot/current)/settings"`
  to the external HTTPS origin (no trailing slash). Run `bash fermplot install` and
  share that HTTPS address. Any proxy must overwrite `X-Real-IP` with the client address
  for rate limits and audit logs. A Caddyfile for a server with public DNS could contain

  ```
  lab.example.org {
      reverse_proxy 127.0.0.1:8080 {
          header_up X-Real-IP {remote_host}
      }
  }
  ```

## Maintain the installation

Allow downtime. Let uploads and jobs finish first. If a command was interrupted or
the computer restarted, run `bash fermplot install`.

- **Back up** with `bash fermplot backup`. Copy the whole printed directory to secure
  off-machine storage. It contains the database, uploads, application files, image
  revision and checksums. Protect it like the original data.
- **Restore** after stopping the old site with `bash fermplot uninstall`, which keeps
  its data. In a new directory containing only a copy of `fermplot`, run
  `bash fermplot restore /path/to/backup 8081` with a trusted backup and free port.
  Sign in with the saved account, check your runs, then reapply HTTPS if needed.
- **Upgrade** with `bash fermplot upgrade`. It pulls the release, backs up, then migrates and checks
  a private copy before switching. If migration or checks fail, the original restarts.
  Keep room for the backup and a second copy. Old Docker volumes are retained.
- **Uninstall** with `bash fermplot uninstall`. This keeps settings and Docker volumes.
  Avoid volume pruning. Run `bash fermplot install` to reconnect them.

**Migration policy.** Once a lab stores data, migrations must preserve it. Upgrades
require the same data generation. The source-only v0.5.0 and image `sha-b31202797`
use generation 3. Generation 4 removed the Effects level-sensitivity format and
migration 0187 requires evidence older records can lack, including recorded acquisition
identity and response dependencies. For upgrades to the current code, start with
a fresh generation 4 install (schema 0187 or later).
Keep the older installation for history and reimport original files separately.

[Ask for help](https://github.com/sophieships/fermplot/issues/new) with the error and
Docker version. Omit lab data, credentials and settings.
