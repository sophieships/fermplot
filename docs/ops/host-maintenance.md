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

Once `ghcr.io/sophieships/fermplot/backend` and `ghcr.io/sophieships/fermplot/frontend`
are public, the deploy account pulls both images anonymously. The build cache stays in
the private `fermplot-backend` and `fermplot-frontend` packages. Keep the publishing
credential on the build workstation.
