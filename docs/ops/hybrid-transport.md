# Hybrid TLS for the edge and backups

## Edge to origin

A browser's connection to Cloudflare and the connection from Cloudflare to the
host negotiate keys independently. Use a locally managed [Cloudflare Tunnel](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/do-more-with-tunnels/local-management/create-local-tunnel/)
for the second leg. The connector uses QUIC with
[post-quantum key exchange required](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/configure-tunnels/run-parameters/#post-quantum).
Tunnel authentication replaces the direct HTTPS path's reliance on Cloudflare's
shared source ranges once that path is closed.

1. Install a supported `cloudflared` package and allow outbound UDP on port 7844.
   Create a named, locally managed tunnel. Put its credentials JSON at
   `/etc/cloudflared/fermplot/tunnel.json` with owner root and mode 0600.
2. Install `infra/alpha/fermplot-cloudflared.service` in `/etc/systemd/system/` and
   `infra/alpha/cloudflared.example.yml` as `/etc/cloudflared/fermplot/config.yml`
   with the tunnel ID filled in. Install the [Cloudflare Origin CA root](https://developers.cloudflare.com/ssl/origin-configuration/origin-ca/#cloudflare-origin-ca-root-certificate)
   for the origin's existing certificate at the template's `caPool` path.
   Keep the configuration and CA root readable by the service. Systemd exposes
   the credentials privately to the service's unprivileged user.
3. Install and reload the updated [host nginx vhost](deploy-production.md#host-vhost).
   Validate ingress before starting the service:

   ```bash
   cloudflared tunnel --config /etc/cloudflared/fermplot/config.yml ingress validate
   sudo systemctl daemon-reload
   sudo systemctl enable --now fermplot-cloudflared.service
   sudo journalctl -u fermplot-cloudflared.service -n 50
   ```

   Require registered connections reporting `protocol=quic`. The unit starts
   the connector with `--post-quantum`, so those connections cannot fall back to
   a classical exchange. Keep normal TLS validation on for the loopback hop.
4. Copy the production ingress rule for a temporary canary hostname above the
   catch-all. Keep the rule's `httpHostHeader`, `originServerName` and `caPool`.
   Restart the connector and point only that hostname at the tunnel with a proxied
   CNAME. Verify `/` returns 200 and an unauthenticated `/api/auth/me` returns 401.
   Check that the nginx access log shows the client address instead of loopback.
5. In the active Terraform inputs, keep `dns_cutover = true` and
   `allow_direct_origin_https = true`, then set `origin_tunnel_id`. Review the
   plan for the application DNS record change before applying. Retest on the
   normal hostname, including sign-in. Remove the canary DNS record and ingress
   rule, then set `allow_direct_origin_https = false` in a second plan. Verify
   only the HTTPS ingress rule is removed and application health stays green.

For rollback after closing direct ingress, first restore
`allow_direct_origin_https = true`. Then clear `origin_tunnel_id` to restore the
proxied A record. Retest the direct path before stopping the connector.

## Backup uploads

Use the [AWS CLI bundled Linux installer](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html)
with a verified signature and version 2.34.54 or newer in the v2 series. The
[bundled release](https://docs.aws.amazon.com/sdkref/latest/guide/pqtls-details.html)
uses an OpenSSL version that prefers the hybrid group. Keep the previous cron
command in place through the first manual test. Supply the new executable by
absolute path so cron cannot find the distribution's client first:

```bash
sudo FERMPLOT_BACKUP_AWS=/usr/local/bin/aws /srv/fermplot/deploy/scripts/ops/pg-backup-to-s3.sh
```

Run the manual backup at an agreed time. If that day's key already exists, the
job creates a new version. Check the upload and heartbeat, then use [CloudTrail
S3 data events](https://docs.aws.amazon.com/AmazonS3/latest/userguide/UsingEncryptionInTransit.PQ-TLS.html#Verifying-hybrid-post-quantum-TLS-with-AWS-CloudTrail)
scoped to the backup prefix. Match the successful `PutObject` or multipart
upload events to that run and require `tlsDetails.keyExchange` to be
`X25519MLKEM768`. A version check identifies a capable client, and the event
shows the group used for that upload. Copy the same `FERMPLOT_BACKUP_AWS` setting
into the root crontab and verify the next scheduled run. If the manual test
fails, keep the previously working cron command while correcting the client.
