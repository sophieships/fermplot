# Sign in with your institution

Keep a local platform administrator for outages. Choose one OpenID Connect
issuer with discovery, authorization codes, S256 PKCE and RS256 ID tokens.

In [Keycloak](https://www.keycloak.org/docs/latest/server_admin/index.html),
create client `fermplot` in realm `research`. Enable **Client authentication** and
**Standard flow**. Register only `https://plots.example.org/api/auth/oidc/callback`.
Keep callback queries out of proxy logs. Store the secret from **Credentials** as
`OIDC_CLIENT_SECRET` on the API server. Apply migrations, add these settings
alongside your JWT configuration and restart the API.

```dotenv
AUTH_MODE=jwt
PUBLIC_APP_URL=https://plots.example.org
ALLOWED_ORIGINS=https://plots.example.org
OIDC_ISSUER=https://login.example.org/realms/research
OIDC_CLIENT_ID=fermplot
```

Sign in by password or invitation. Choose **Link institution account** in the
profile menu. Enter your current fermPlot password, including the one you set
when accepting an invitation. Check the provider and account ID shown after
linking. Matching emails never link accounts. Sign out of fermPlot and test
**Sign in with your institution**. Provider sessions remain active after logout.

## Admission

By default, invite people first. To admit new accounts without workspaces or
roles, set `OIDC_ALLOWED_DOMAINS=example.org,lab.example.org`. Require the provider
to verify ownership. Only an exact email domain and `email_verified: true` in the
signed ID token qualify. Pending requests stay in review. If either claim is
absent, the list admits nobody. Invite people and have them link instead.

- [Google Workspace](https://developers.google.com/identity/openid-connect/openid-connect)
  uses `https://accounts.google.com`. Restrict the app to your organization.
  Linking asks users to select an account.
- [Microsoft Entra ID](https://learn.microsoft.com/en-us/entra/identity-platform/id-token-claims-reference)
  needs `https://login.microsoftonline.com/<tenant-ID>/v2.0`. Only the directory
  UUID matches the issuer. Avoid domains and `common`. Default tokens lack `email_verified`.
- [Okta](https://developer.okta.com/docs/guides/add-an-external-idp/oktatookta/main/)
  may omit email from ID tokens. fermPlot skips UserInfo. Confirm your tenant
  enforces [email ownership](https://developer.okta.com/docs/guides/submit-app-overview/).

## Recovery

After linking, optionally set `OIDC_ADMIN_PASSWORD_ONLY=true` and restart the API
to reserve password login and resets for platform administrators. For unfinished
linking, choose **Resend invite** on the approved request. For accounts created
through `POST /api/users`, use `POST /api/users/{user_id}/invite` instead.
Check the API log for `OIDC refused`. Disable departing users locally.

Password resets preserve institutional logins. To remove a wrong link or
change issuers, verify the fermPlot user UUID and run
`python -m app.db.bootstrap_admin --unlink-oidc USER_ID` in the API container.
This ends all browser sessions and invalidates invitation and reset links for
that account. Review delegated credentials separately. Use a password or fresh
invitation to link again.
