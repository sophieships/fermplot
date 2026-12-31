# Sign in with your institution

Keep a working local platform administrator account. Use a single OpenID Connect
issuer that supports discovery, authorization codes with S256 PKCE and RS256 ID
tokens. Use a tenant-specific issuer for Microsoft Entra ID.

For example, in the [Keycloak administration console](https://www.keycloak.org/docs/latest/server_admin/index.html),
create an OpenID Connect client named `fermplot` in the `research` realm. Enable
**Client authentication** and **Standard flow**. Set the one valid redirect URI to
`https://plots.example.org/api/auth/oidc/callback`. Supply the client secret from
**Credentials** as `OIDC_CLIENT_SECRET` in the API server's secret store. Keep
callback queries out of proxy logs. Set these backend variables alongside the
existing JWT settings, apply migrations and restart the API.

```dotenv
AUTH_MODE=jwt
PUBLIC_APP_URL=https://plots.example.org
ALLOWED_ORIGINS=https://plots.example.org
OIDC_ISSUER=https://login.example.org/realms/research
OIDC_CLIENT_ID=fermplot
```

By default, people sign in with their password or accept an approved invitation,
then select **Link institution account** in their profile menu and authenticate
with the provider. Matching email addresses never link accounts. Sign out and
test **Sign in with your institution**. Signing out ends the fermPlot session only.

To admit new people automatically, set `OIDC_ALLOWED_DOMAINS=example.org,lab.example.org`.
Only list domains whose addresses the provider verifies. The ID token must carry
`email_verified: true` and an email in an exact listed domain. Pending requests
stay in review. New accounts have no roles or workspaces. Add each person to a
workspace separately. Changing the list does not revoke access. Disable departing
users in fermPlot.

After existing users link their accounts, set `OIDC_ADMIN_PASSWORD_ONLY=true`
to limit password sign-in and resets to platform administrators. An administrator's
one-use invitation can still start the first session for linking. Restart the API
after configuration changes.
