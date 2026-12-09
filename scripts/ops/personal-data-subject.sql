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

CREATE TEMP TABLE privacy_workspace_labels ON COMMIT DROP AS
WITH approvals AS (
    SELECT a.after_json ->> 'workspace_id' AS workspace_id,
        a.after_json ->> 'workspace_slug' AS approved_slug,
        rtrim(
            left(a.after_json ->> 'display_name', 255 - length('''s Lab')),
            U&'\0009\000a\000b\000c\000d\001c\001d\001e\001f\0020\0085\00a0\1680'
                || U&'\2000\2001\2002\2003\2004\2005\2006\2007\2008\2009\200a\2028\2029\202f\205f\3000'
        ) || '''s Lab' AS generated_name
    FROM audit_logs AS a
    WHERE a.target_type = 'access_request' AND a.action = 'review'
      AND a.target_id IN (SELECT id FROM privacy_requests)
      AND a.after_json ->> 'status' = 'approved'
      AND a.after_json ->> 'workspace_id' IS NOT NULL
      AND a.after_json ->> 'display_name' IS NOT NULL
), generated AS (
    SELECT *,
        -- Python lower() maps only dotted I and the Kelvin sign from outside ASCII into it.
        trim(BOTH '-' FROM left(trim(BOTH '-' FROM regexp_replace(
            translate(replace(generated_name, U&'\0130', 'i-'),
                U&'ABCDEFGHIJKLMNOPQRSTUVWXYZ\212a', 'abcdefghijklmnopqrstuvwxyzk')
                COLLATE "C", '[^a-z0-9]+', '-', 'g'
        )), 80)) AS generated_slug,
        substring(approved_slug FROM '-([2-9]|[1-9][0-9]+)$') AS slug_counter
    FROM approvals
)
SELECT workspace_id, generated_name, generated_slug,
    CASE WHEN approved_slug = left(generated_slug, 79 - length(slug_counter)) || '-' || slug_counter
        THEN approved_slug END AS numbered_slug
FROM generated;

CREATE TEMP TABLE privacy_workspaces ON COMMIT DROP AS
WITH matches AS (
    SELECT w.id, bool_or(w.name = label.generated_name) AS name_matches,
        bool_or(w.slug = label.generated_slug
                OR w.slug IS NOT DISTINCT FROM label.numbered_slug) AS slug_matches
    FROM workspaces AS w JOIN privacy_workspace_labels AS label ON w.id::text = label.workspace_id
    GROUP BY w.id
)
SELECT id, name_matches, slug_matches
FROM matches WHERE name_matches OR slug_matches;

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
