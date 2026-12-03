# Production host maintenance

Use a maintenance window for kernel, runtime, or proxy updates that can interrupt
the application. Keep SSH access available throughout the window.

## Before the update

- Confirm the most recent database backup and the latest data-volume snapshot.
  Use the [backup and recovery checks](deploy-production.md#i-backups-and-restore)
  to confirm the artifacts are usable.
- Check that no release, restore, or slot swap is in progress. Record the
  running image tags and confirm the application responds before starting.
- On the host, check the current kernel and whether Ubuntu already requests a
  reboot. Refresh APT metadata and review proposed updates before installing.

```bash
uname -r
if test -f /var/run/reboot-required; then cat /var/run/reboot-required; fi
sudo apt-get update
sudo apt-get --simulate upgrade
```

Install the reviewed updates during the window. If Ubuntu requests a reboot,
confirm the expected kernel is installed before rebooting.

## After the update or reboot

On the host, check the kernel, data mount, Docker, and nginx before doing
anything that starts or recreates containers. Use the Compose files and env file
from the current deployment directory.

```bash
uname -r
mountpoint /srv/fermplot
sudo systemctl is-active docker nginx
sudo nginx -t
cd /srv/fermplot/deploy
docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml ps
```

If the data volume is missing, stop and restore the mount before starting the
stack. Once the containers are healthy, follow the
[deployment health checks](deploy-production.md#5-health-checks) through both
the local proxy and the public URL. Confirm the next scheduled backup and its
heartbeat.

## Registry access

For private images, use an expiring GitHub classic PAT with `read:packages` and
package access limited to the images the host pulls. Use a pull identity with no
publish access. Keep the publishing credential on the build workstation.

Configure a [Docker credential helper](https://docs.docker.com/reference/cli/docker/login/#credential-stores)
for `ghcr.io` under the host account that runs deployments. On a headless host,
install `pass` and `docker-credential-pass`, then initialize `pass` with the deploy
account's GPG key. If the account previously stored an inline token, run
`docker logout ghcr.io` before enabling the helper. Merge
`{"credHelpers":{"ghcr.io":"pass"}}` into that account's `~/.docker/config.json`.
Confirm the deploy account can unlock the store through SSH.

Send the token on standard input from the workstation:

```bash
ssh "$DEPLOY_HOST" "docker login ghcr.io -u '$REGISTRY_USER' --password-stdin" < "$TOKEN_FILE"
```

Set `DEPLOY_HOST`, `REGISTRY_USER`, and `TOKEN_FILE` on the workstation before
running the command.

`--password-stdin` keeps the token out of the command arguments. Docker saves it
in the configured helper. Without a helper, Docker can save it in
`~/.docker/config.json`. Verify both image pulls through the same SSH path used
for deploys before revoking the superseded token. Track the expiration and
rotate before the next deploy that needs a pull.
