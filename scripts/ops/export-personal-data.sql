SELECT jsonb_build_object(
    'users', COALESCE((
        SELECT jsonb_agg(to_jsonb(u) - 'password_hash' ORDER BY u.id)
        FROM users AS u WHERE u.id::text IN (SELECT id FROM privacy_users)
    ), '[]'::jsonb),
    'access_requests', COALESCE((
        SELECT jsonb_agg(to_jsonb(r) ORDER BY r.id)
        FROM access_requests AS r WHERE r.id::text IN (SELECT id FROM privacy_requests)
    ), '[]'::jsonb),
    'oidc_identities', COALESCE((
        SELECT jsonb_agg(to_jsonb(i) ORDER BY i.user_id)
        FROM oidc_identities AS i WHERE i.user_id::text IN (SELECT id FROM privacy_users)
    ), '[]'::jsonb),
    'user_sessions', COALESCE((
        SELECT jsonb_agg(to_jsonb(s) - ARRAY['current_token_id', 'previous_token_id'] ORDER BY s.id)
        FROM user_sessions AS s WHERE s.user_id::text IN (SELECT id FROM privacy_users)
    ), '[]'::jsonb),
    'user_roles', COALESCE((
        SELECT jsonb_agg(to_jsonb(r) ORDER BY r.user_id, r.role_id)
        FROM user_roles AS r WHERE r.user_id::text IN (SELECT id FROM privacy_users)
    ), '[]'::jsonb),
    'workspace_memberships', COALESCE((
        SELECT jsonb_agg(to_jsonb(m) ORDER BY m.id)
        FROM workspace_memberships AS m WHERE m.user_id::text IN (SELECT id FROM privacy_users)
    ), '[]'::jsonb),
    'workspaces', COALESCE((
        SELECT jsonb_agg(jsonb_build_object('id', w.id, 'name', w.name, 'slug', w.slug) ORDER BY w.id)
        FROM workspaces AS w JOIN privacy_workspaces USING (id)
    ), '[]'::jsonb),
    'delegated_credentials', COALESCE((
        SELECT jsonb_agg(to_jsonb(c) - 'secret_hash' ORDER BY c.id)
        FROM delegated_credentials AS c JOIN privacy_credentials USING (id)
    ), '[]'::jsonb),
    'delegated_credential_scopes', COALESCE((
        SELECT jsonb_agg(to_jsonb(s) ORDER BY s.credential_id, s.scope)
        FROM delegated_credential_scopes AS s WHERE s.credential_id IN (
            SELECT id FROM privacy_credentials
        )
    ), '[]'::jsonb),
    'delegated_credential_runs', COALESCE((
        SELECT jsonb_agg(to_jsonb(r) ORDER BY r.credential_id, r.run_id)
        FROM delegated_credential_runs AS r WHERE r.credential_id IN (
            SELECT id FROM privacy_credentials
        )
    ), '[]'::jsonb),
    'delegated_credential_usage', COALESCE((
        SELECT jsonb_agg(to_jsonb(u) ORDER BY u.credential_id)
        FROM delegated_credential_usage AS u WHERE u.credential_id IN (
            SELECT id FROM privacy_credentials
        )
    ), '[]'::jsonb),
    'audit_logs', COALESCE((
        SELECT jsonb_agg(to_jsonb(a) ORDER BY a.event_time, a.id)
        FROM audit_logs AS a JOIN privacy_audit USING (id, event_time)
    ), '[]'::jsonb)
);
