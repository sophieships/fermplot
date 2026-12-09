UPDATE audit_logs AS a
SET ip_address = NULL,
    user_agent = NULL,
    before_json = CASE WHEN picked.subject_snapshot AND jsonb_typeof(a.before_json) = 'object'
        THEN a.before_json - ARRAY['email', 'display_name', 'name'] ELSE a.before_json END,
    after_json = CASE WHEN picked.subject_snapshot AND jsonb_typeof(a.after_json) = 'object'
        THEN a.after_json - ARRAY['email', 'display_name', 'name'] ELSE a.after_json END
FROM privacy_audit AS picked
WHERE (a.id, a.event_time) = (picked.id, picked.event_time);

DELETE FROM access_requests AS r WHERE r.id::text IN (SELECT id FROM privacy_requests);
UPDATE access_requests SET decided_by_user_id = NULL
WHERE decided_by_user_id::text IN (SELECT id FROM privacy_users);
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
