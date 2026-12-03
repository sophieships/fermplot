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
5. Rehearse the DNS change in both directions on the canary. The provider
   replaces records when their type changes, and the Cloudflare API
   [requires delete and create](https://developers.cloudflare.com/fundamentals/api/reference/deprecations/#2026-01-23).
   Use one [DNS batch request](https://developers.cloudflare.com/api/resources/dns/subresources/records/methods/batch/)
   with a delete for the current record ID and a post for the new record.
   Cloudflare applies the batch in one database transaction, then propagates
   the changes independently. Schedule a maintenance window for production.
6. Record the original proxied A record's ID and settings. Pause other Terraform
   runs and save `terraform state pull` to a private backup outside the checkout.
   Keep direct HTTPS ingress open. In the approved window, submit the same
   rehearsed batch for the application hostname using its current record ID:

   ```json
   {
     "deletes": [{"id": "<old-record-id>"}],
     "posts": [{
       "type": "CNAME",
       "name": "alpha.fermplot.com",
       "content": "<tunnel-id>.cfargotunnel.com",
       "proxied": true,
       "ttl": 1,
       "comment": "fermPlot alpha Cloudflare Tunnel"
     }]
   }
   ```

   Verify the new proxied CNAME and save its record ID. Set `origin_tunnel_id`
   in the active Terraform inputs and leave `dns_cutover = true`. With the
   usual backend and inputs, forget the old record ID and import the new one:

   ```bash
   terraform state rm 'cloudflare_record.alpha[0]'
   terraform import 'cloudflare_record.alpha[0]' "$ZONE_ID/$NEW_RECORD_ID"
   terraform plan
   ```

   If the provider proposes an in-place update after import, verify that every
   planned value matches the live record. Apply only that reconciliation, then
   require a plan with no DNS changes before resuming other Terraform runs. If
   import fails, leave other runs paused and reconcile the observed record ID.
   The resource's `prevent_destroy` guard blocks replacement and also blocks
   turning `dns_cutover` off while the record is managed.
7. Verify the normal hostname after propagation, including sign-in. Set
   `allow_direct_origin_https = false` in a separate plan. Require the plan to
   remove only the HTTPS ingress rule. Verify application health again before
   removing the canary DNS record and ingress rule.

### Roll back the origin switch

If ingress was closed, reopen it first with `allow_direct_origin_https = true`
and verify the direct origin is healthy. Keep the tunnel running. Submit a DNS
batch that deletes the live CNAME by its current ID and posts the A record with
its saved settings. Verify propagation and application health on the direct
path. Clear `origin_tunnel_id`, back up the current state, then remove any old
binding and import the returned A record ID. Follow the same reconciliation
checks and require a plan with no DNS changes before stopping the connector.

## Backup uploads

Use the [AWS CLI bundled Linux installer](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html)
with a verified signature and version 2.34.54 or newer in the v2 series. The
[bundled release](https://docs.aws.amazon.com/sdkref/latest/guide/pqtls-details.html)
uses an OpenSSL version that prefers the hybrid group. Keep the previous cron
command in place through the first manual test. Enable CloudTrail S3 write
data events for the backup bucket and prefix before running that test. Supply
the new executable by absolute path so cron cannot find the distribution's
client first:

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
