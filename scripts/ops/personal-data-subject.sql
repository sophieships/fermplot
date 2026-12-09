SET LOCAL search_path = pg_catalog, public;

CREATE TEMP TABLE privacy_email (email text NOT NULL CHECK (email <> '')) ON COMMIT DROP;
INSERT INTO privacy_email VALUES (lower(btrim(current_setting('fermplot.privacy_email'))));

CREATE TEMP TABLE privacy_identity_matches ON COMMIT DROP AS
SELECT a.target_type, a.target_id, a.after_json ->> 'user_id' AS approved_user_id
FROM audit_logs AS a, privacy_email AS person
WHERE a.target_type IN ('user', 'access_request')
  AND a.target_id IS NOT NULL
  AND person.email IN (
      lower(btrim(a.before_json ->> 'email')), lower(btrim(a.after_json ->> 'email'))
  );

CREATE TEMP TABLE privacy_users ON COMMIT DROP AS
SELECT u.id::text AS id
FROM users AS u, privacy_email AS person
WHERE lower(btrim(u.email)) = person.email
UNION
SELECT r.user_id::text
FROM access_requests AS r, privacy_email AS person
WHERE lower(btrim(r.email)) = person.email AND r.user_id IS NOT NULL
UNION
SELECT target_id FROM privacy_identity_matches WHERE target_type = 'user'
UNION
SELECT approved_user_id FROM privacy_identity_matches
WHERE target_type = 'access_request' AND approved_user_id IS NOT NULL;

CREATE TEMP TABLE privacy_requests ON COMMIT DROP AS
SELECT r.id::text AS id
FROM access_requests AS r, privacy_email AS person
WHERE lower(btrim(r.email)) = person.email OR r.user_id::text IN (SELECT id FROM privacy_users)
UNION
SELECT target_id FROM privacy_identity_matches WHERE target_type = 'access_request'
UNION
SELECT a.target_id FROM audit_logs AS a
WHERE a.target_type = 'access_request'
  AND a.after_json ->> 'user_id' IN (SELECT id FROM privacy_users);

CREATE TEMP TABLE privacy_credentials ON COMMIT DROP AS
SELECT c.id, c.user_id, EXISTS (
    SELECT 1 FROM command_receipts AS receipt WHERE receipt.delegated_credential_id = c.id
) AS has_receipt
FROM delegated_credentials AS c
WHERE c.user_id::text IN (SELECT id FROM privacy_users);

CREATE TEMP TABLE privacy_audit ON COMMIT DROP AS
WITH candidates AS (
    SELECT a.id, a.event_time, a.principal_id,
        CASE a.target_type
            WHEN 'user' THEN a.target_id IN (SELECT id FROM privacy_users)
            WHEN 'access_request' THEN a.target_id IN (SELECT id FROM privacy_requests)
            WHEN 'delegated_credential' THEN a.target_id IN (
                SELECT id::text FROM privacy_credentials
            )
            ELSE false
        END AS subject_snapshot
    FROM audit_logs AS a
)
SELECT id, event_time, subject_snapshot
FROM candidates
WHERE subject_snapshot OR principal_id::text IN (SELECT id FROM privacy_users);
