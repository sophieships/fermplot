SELECT 'users' AS source, u.id, u.email
FROM users AS u WHERE u.id::text IN (SELECT id FROM privacy_users)
UNION ALL
SELECT 'access_requests', r.id, r.email
FROM access_requests AS r WHERE r.id::text IN (SELECT id FROM privacy_requests)
ORDER BY source DESC, id;

SELECT 'users' AS table_name, count(*) AS matched_rows
FROM users WHERE id::text IN (SELECT id FROM privacy_users)
UNION ALL
SELECT 'access_requests', count(*) FROM access_requests
WHERE id::text IN (SELECT id FROM privacy_requests)
   OR decided_by_user_id::text IN (SELECT id FROM privacy_users)
UNION ALL
SELECT 'oidc_identities', count(*) FROM oidc_identities WHERE user_id::text IN (SELECT id FROM privacy_users)
UNION ALL
SELECT 'user_sessions', count(*) FROM user_sessions WHERE user_id::text IN (SELECT id FROM privacy_users)
UNION ALL
SELECT 'workspace_memberships', count(*) FROM workspace_memberships
WHERE user_id::text IN (SELECT id FROM privacy_users)
UNION ALL
SELECT 'workspaces', count(*) FROM privacy_workspaces
UNION ALL
SELECT 'user_roles', count(*) FROM user_roles WHERE user_id::text IN (SELECT id FROM privacy_users)
UNION ALL
SELECT 'delegated_credentials', count(*) FROM privacy_credentials
UNION ALL
SELECT 'delegated_credential_scopes', count(*) FROM delegated_credential_scopes
WHERE credential_id IN (SELECT id FROM privacy_credentials)
UNION ALL
SELECT 'delegated_credential_runs', count(*) FROM delegated_credential_runs
WHERE credential_id IN (SELECT id FROM privacy_credentials)
UNION ALL
SELECT 'delegated_credential_usage', count(*) FROM delegated_credential_usage
WHERE credential_id IN (SELECT id FROM privacy_credentials)
UNION ALL
SELECT 'audit_logs', count(*) FROM privacy_audit;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM users WHERE id::text IN (SELECT id FROM privacy_users))
       AND NOT EXISTS (SELECT 1 FROM access_requests WHERE id::text IN (SELECT id FROM privacy_requests))
    THEN
        RAISE EXCEPTION 'No user or access request matches the verified email address';
    END IF;
END $$;

WITH redacted_snapshots AS (
    SELECT a.id, a.event_time, snapshot.is_before,
        snapshot.payload - ARRAY['email', 'display_name', 'name'] - ARRAY(
            SELECT field.key
            FROM (VALUES ('workspace_name'), ('workspace_slug'), ('slug')) AS field(key)
            WHERE EXISTS (
                SELECT 1 FROM privacy_workspace_labels AS label
                WHERE COALESCE(snapshot.payload ->> 'workspace_id', a.workspace_id::text,
                    label.workspace_id) = label.workspace_id
                  AND CASE WHEN field.key = 'workspace_name'
                      THEN snapshot.payload ->> field.key = label.generated_name
                      ELSE snapshot.payload ->> field.key IN (label.generated_slug, label.numbered_slug)
                  END
            )
        ) AS payload
    FROM audit_logs AS a JOIN privacy_audit AS picked USING (id, event_time)
    CROSS JOIN LATERAL (VALUES (true, a.before_json), (false, a.after_json))
        AS snapshot(is_before, payload)
    WHERE picked.subject_snapshot AND jsonb_typeof(snapshot.payload) = 'object'
)
UPDATE audit_logs AS a
SET ip_address = NULL,
    user_agent = NULL,
    before_json = COALESCE(old.payload, a.before_json),
    after_json = COALESCE(new.payload, a.after_json)
FROM privacy_audit AS picked
LEFT JOIN redacted_snapshots AS old
    ON (old.id, old.event_time) = (picked.id, picked.event_time) AND old.is_before
LEFT JOIN redacted_snapshots AS new
    ON (new.id, new.event_time) = (picked.id, picked.event_time) AND NOT new.is_before
WHERE (a.id, a.event_time) = (picked.id, picked.event_time);

WITH replacements AS (
    SELECT picked.id, picked.name_matches, picked.slug_matches, labels.slug
    FROM privacy_workspaces AS picked
    LEFT JOIN LATERAL (
        SELECT candidate.slug
        FROM generate_series(1, (SELECT count(*) + 1 FROM workspaces)) AS counter(value)
        CROSS JOIN LATERAL (
            SELECT 'workspace-' || picked.id
                || CASE WHEN counter.value > 1 THEN '-' || counter.value ELSE '' END AS slug
        ) AS candidate
        WHERE picked.slug_matches AND NOT EXISTS (
            SELECT 1 FROM workspaces AS w WHERE w.slug = candidate.slug
        )
        ORDER BY counter.value
        LIMIT 1
    ) AS labels ON true
)
UPDATE workspaces AS w
SET name = CASE WHEN replacements.name_matches THEN 'Workspace ' || w.id ELSE w.name END,
    slug = CASE WHEN replacements.slug_matches THEN replacements.slug ELSE w.slug END,
    updated_at = CURRENT_TIMESTAMP
FROM replacements WHERE w.id = replacements.id;

DELETE FROM access_requests AS r WHERE r.id::text IN (SELECT id FROM privacy_requests);
UPDATE access_requests SET decided_by_user_id = NULL
WHERE decided_by_user_id::text IN (SELECT id FROM privacy_users);
DELETE FROM oidc_identities WHERE user_id::text IN (SELECT id FROM privacy_users);
DELETE FROM user_sessions WHERE user_id::text IN (SELECT id FROM privacy_users);
DELETE FROM workspace_memberships WHERE user_id::text IN (SELECT id FROM privacy_users);
DELETE FROM user_roles WHERE user_id::text IN (SELECT id FROM privacy_users);

DELETE FROM delegated_credential_usage WHERE credential_id IN (SELECT id FROM privacy_credentials);
DELETE FROM delegated_credential_runs WHERE credential_id IN (SELECT id FROM privacy_credentials);
DELETE FROM delegated_credential_scopes WHERE credential_id IN (SELECT id FROM privacy_credentials);

DELETE FROM delegated_credentials AS c USING privacy_credentials AS picked
WHERE c.id = picked.id AND NOT picked.has_receipt;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM privacy_credentials WHERE has_receipt) THEN
        -- Receipts pin these credentials. The table lock keeps the exception inside this transaction.
        ALTER TABLE delegated_credentials DISABLE TRIGGER delegated_credentials_immutable;
        WITH replacements AS (
            SELECT id, encode(sha256(uuid_send(gen_random_uuid())), 'hex') AS digest
            FROM privacy_credentials WHERE has_receipt
        )
        UPDATE delegated_credentials AS c
        SET name = 'Deleted credential',
            secret_hash = r.digest,
            fingerprint = left(encode(sha256(decode(r.digest, 'escape')), 'hex'), 16),
            revoked_at = COALESCE(c.revoked_at, CURRENT_TIMESTAMP),
            revoked_reason = COALESCE(c.revoked_reason, 'user_deactivated')
        FROM replacements AS r
        WHERE c.id = r.id;
        ALTER TABLE delegated_credentials ENABLE TRIGGER delegated_credentials_immutable;
    END IF;
END $$;

UPDATE users AS u
SET email = u.id::text || '@deleted.invalid',
    display_name = 'Deleted account',
    password_hash = NULL,
    is_active = false,
    link_generation = u.link_generation + 1,
    reset_generation = u.reset_generation + 1
WHERE u.id IN (SELECT user_id FROM privacy_credentials WHERE has_receipt);

DELETE FROM users AS u
WHERE u.id::text IN (SELECT id FROM privacy_users)
  AND u.id NOT IN (SELECT user_id FROM privacy_credentials WHERE has_receipt);
