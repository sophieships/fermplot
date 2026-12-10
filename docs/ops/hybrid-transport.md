# Hybrid TLS for the edge and backups

## Edge to origin

A browser's connection to Cloudflare and the connection from Cloudflare to the
host negotiate keys independently. Use a locally managed [Cloudflare Tunnel](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/do-more-with-tunnels/local-management/create-local-tunnel/)
for the second leg. The connector uses QUIC with
[post-quantum key exchange required](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/configure-tunnels/run-parameters/#post-quantum).
Tunnel authentication replaces the direct HTTPS path's reliance on Cloudflare's
shared source ranges once you close that path.

### Set up the connector

Systemd exposes the credentials privately to the service's unprivileged user.

1. Install a supported `cloudflared` package.
1. Allow outbound UDP on port 7844.
1. Create a named, locally managed tunnel.
1. Put its credentials JSON at `/etc/cloudflared/fermplot/tunnel.json` with owner root and mode 0600.
1. Install `infra/alpha/fermplot-cloudflared.service` in `/etc/systemd/system/`.
1. Install `infra/alpha/cloudflared.example.yml` as `/etc/cloudflared/fermplot/config.yml` with the tunnel ID.
1. Install the [Cloudflare Origin CA root](https://developers.cloudflare.com/ssl/origin-configuration/origin-ca/#cloudflare-origin-ca-root-certificate)
   for the existing origin certificate at the template's `caPool` path.
1. Keep the configuration and CA root readable by the service.
1. Install the updated [host nginx vhost](deploy-production.md#host-vhost).
1. Reload the updated vhost.
1. Run the connector startup commands in order, starting with ingress validation:

   ```bash
   cloudflared tunnel --config /etc/cloudflared/fermplot/config.yml ingress validate
   sudo systemctl daemon-reload
   sudo systemctl enable --now fermplot-cloudflared.service
   sudo journalctl -u fermplot-cloudflared.service -n 50
   ```

1. Require registered connections that report `protocol=quic`.

The unit starts the connector with `--post-quantum`, so those connections cannot fall
back to a classical exchange. Keep normal TLS validation on for the loopback hop.

### Rehearse on a temporary hostname

The provider replaces records when their type changes. The Cloudflare API
[requires delete and create](https://developers.cloudflare.com/fundamentals/api/reference/deprecations/#2026-01-23).
The DNS change uses one [DNS batch request](https://developers.cloudflare.com/api/resources/dns/subresources/records/methods/batch/)
with a delete for the current record ID and a post for the new record. Cloudflare
applies the batch in one database transaction, then propagates the changes independently.

1. Copy the production ingress rule for a temporary canary hostname above the catch-all.
1. Keep the rule's `httpHostHeader`, `originServerName` and `caPool`.
1. Restart the connector.
1. Point only the canary hostname at the tunnel with a proxied CNAME.
1. Verify that `/` returns 200.
1. Verify that an unauthenticated `/api/auth/me` returns 401.
1. Check that the nginx access log shows the client address instead of loopback.
1. Rehearse the DNS change in both directions on the canary.

### Switch the application hostname

1. Schedule a maintenance window for production.
1. Record the original proxied A record's ID and settings.
1. Pause other Terraform runs.
1. Save `terraform state pull` to a private backup outside the checkout.
1. Keep direct HTTPS ingress open.
1. In the approved window, submit the rehearsed batch for the application hostname using its current record ID:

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

1. Verify the new proxied CNAME.
1. Save the new record ID.
1. Set `origin_tunnel_id` in the active Terraform inputs.
1. Leave `dns_cutover = true`.
1. With the usual backend and inputs, replace the old record binding with the new one:

   ```bash
   terraform state rm 'cloudflare_record.alpha[0]'
   terraform import 'cloudflare_record.alpha[0]' "$ZONE_ID/$NEW_RECORD_ID"
   terraform plan
   ```

If import fails, leave other Terraform runs paused and reconcile the observed record ID.
The resource's `prevent_destroy` guard blocks replacement. It also blocks turning
`dns_cutover` off while Terraform manages the record.

1. If the provider proposes an in-place update after import, confirm every planned value matches the live record.
1. Apply only that reconciliation if the provider proposes an in-place update.
1. Require a plan with no DNS changes before resuming other Terraform runs.
1. Verify the normal hostname after propagation, including sign-in.
1. Set `allow_direct_origin_https = false` in a separate plan.
1. Require the plan to remove only the HTTPS ingress rule.
1. Verify application health again before removing the canary DNS record and ingress rule.

### Roll back the origin switch

If you closed ingress, reopen it first with `allow_direct_origin_https = true`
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
sudo FERMPLOT_BACKUP_AWS=/usr/local/bin/aws /srv/fermplot/deploy/scripts/ops/pg-backup-to-s3.sh --suffix tls-check
```

Run the manual backup at an agreed time. Use a fresh suffix for each attempt.
Check the upload and heartbeat, then use [CloudTrail
S3 data events](https://docs.aws.amazon.com/AmazonS3/latest/userguide/UsingEncryptionInTransit.PQ-TLS.html#Verifying-hybrid-post-quantum-TLS-with-AWS-CloudTrail)
scoped to the backup prefix. Match the successful `PutObject` or multipart
upload events to that run and require `tlsDetails.keyExchange` to be
`X25519MLKEM768`. A version check identifies a capable client. The event shows which
group the client used for that upload.

Copy the same `FERMPLOT_BACKUP_AWS` setting
into the root crontab and verify the next scheduled run. If the manual test
fails, keep the previously working cron command while correcting the client.
