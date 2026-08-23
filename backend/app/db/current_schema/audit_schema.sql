CREATE TABLE public.audit_chain_head (
    id smallint NOT NULL,
    latest_audit_id bigint,
    latest_hash character varying(64),
    CONSTRAINT audit_chain_head_id_check CHECK ((id = 1)),
    CONSTRAINT audit_chain_head_latest_hash_check CHECK (((latest_hash IS NULL) OR (char_length((latest_hash)::text) = 64)))
);

CREATE TABLE public.audit_logs (
    id bigint NOT NULL,
    event_time timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    actor character varying(255) NOT NULL,
    action character varying(50) NOT NULL,
    target_type character varying(50) NOT NULL,
    target_id character varying(64),
    before_json jsonb,
    after_json jsonb,
    request_id character varying(64),
    ip_address character varying(45),
    user_agent character varying(255),
    row_hash character varying(64) NOT NULL,
    prev_hash character varying(64),
    workspace_id uuid,
    hash_version smallint DEFAULT 2 NOT NULL,
    CONSTRAINT audit_logs_action_check CHECK (((action)::text = ANY (ARRAY[('create'::character varying)::text, ('update'::character varying)::text, ('delete'::character varying)::text, ('review'::character varying)::text, ('upload'::character varying)::text, ('ingest'::character varying)::text, ('verify'::character varying)::text]))),
    CONSTRAINT audit_logs_hash_version_check CHECK ((hash_version = 2)),
    CONSTRAINT audit_logs_prev_hash_check CHECK (((prev_hash IS NULL) OR (char_length((prev_hash)::text) = 64))),
    CONSTRAINT audit_logs_row_hash_check CHECK ((char_length((row_hash)::text) = 64)),
    CONSTRAINT audit_logs_target_type_check CHECK (((target_type)::text = ANY ((ARRAY['access_request'::character varying, 'assay_result'::character varying, 'curation_action'::character varying, 'data_source'::character varying, 'derived_metric'::character varying, 'ingestion_job'::character varying, 'measurement'::character varying, 'metric'::character varying, 'metric_quality_rules'::character varying, 'metric_mapping'::character varying, 'process_phase'::character varying, 'run'::character varying, 'run_event'::character varying, 'sample'::character varying, 'upload'::character varying, 'user'::character varying])::text[])))
)
PARTITION BY RANGE (event_time);

CREATE SEQUENCE public.audit_logs_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.audit_logs_id_seq OWNED BY public.audit_logs.id;

CREATE TABLE public.audit_logs_2026_05 (
    id bigint DEFAULT nextval('public.audit_logs_id_seq'::regclass) NOT NULL,
    event_time timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    actor character varying(255) NOT NULL,
    action character varying(50) NOT NULL,
    target_type character varying(50) NOT NULL,
    target_id character varying(64),
    before_json jsonb,
    after_json jsonb,
    request_id character varying(64),
    ip_address character varying(45),
    user_agent character varying(255),
    row_hash character varying(64) NOT NULL,
    prev_hash character varying(64),
    workspace_id uuid,
    hash_version smallint DEFAULT 2 NOT NULL,
    CONSTRAINT audit_logs_action_check CHECK (((action)::text = ANY (ARRAY[('create'::character varying)::text, ('update'::character varying)::text, ('delete'::character varying)::text, ('review'::character varying)::text, ('upload'::character varying)::text, ('ingest'::character varying)::text, ('verify'::character varying)::text]))),
    CONSTRAINT audit_logs_hash_version_check CHECK ((hash_version = 2)),
    CONSTRAINT audit_logs_prev_hash_check CHECK (((prev_hash IS NULL) OR (char_length((prev_hash)::text) = 64))),
    CONSTRAINT audit_logs_row_hash_check CHECK ((char_length((row_hash)::text) = 64)),
    CONSTRAINT audit_logs_target_type_check CHECK (((target_type)::text = ANY ((ARRAY['access_request'::character varying, 'assay_result'::character varying, 'curation_action'::character varying, 'data_source'::character varying, 'derived_metric'::character varying, 'ingestion_job'::character varying, 'measurement'::character varying, 'metric'::character varying, 'metric_quality_rules'::character varying, 'metric_mapping'::character varying, 'process_phase'::character varying, 'run'::character varying, 'run_event'::character varying, 'sample'::character varying, 'upload'::character varying, 'user'::character varying])::text[])))
);

CREATE TABLE public.audit_logs_2026_06 (
    id bigint DEFAULT nextval('public.audit_logs_id_seq'::regclass) NOT NULL,
    event_time timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    actor character varying(255) NOT NULL,
    action character varying(50) NOT NULL,
    target_type character varying(50) NOT NULL,
    target_id character varying(64),
    before_json jsonb,
    after_json jsonb,
    request_id character varying(64),
    ip_address character varying(45),
    user_agent character varying(255),
    row_hash character varying(64) NOT NULL,
    prev_hash character varying(64),
    workspace_id uuid,
    hash_version smallint DEFAULT 2 NOT NULL,
    CONSTRAINT audit_logs_action_check CHECK (((action)::text = ANY (ARRAY[('create'::character varying)::text, ('update'::character varying)::text, ('delete'::character varying)::text, ('review'::character varying)::text, ('upload'::character varying)::text, ('ingest'::character varying)::text, ('verify'::character varying)::text]))),
    CONSTRAINT audit_logs_hash_version_check CHECK ((hash_version = 2)),
    CONSTRAINT audit_logs_prev_hash_check CHECK (((prev_hash IS NULL) OR (char_length((prev_hash)::text) = 64))),
    CONSTRAINT audit_logs_row_hash_check CHECK ((char_length((row_hash)::text) = 64)),
    CONSTRAINT audit_logs_target_type_check CHECK (((target_type)::text = ANY ((ARRAY['access_request'::character varying, 'assay_result'::character varying, 'curation_action'::character varying, 'data_source'::character varying, 'derived_metric'::character varying, 'ingestion_job'::character varying, 'measurement'::character varying, 'metric'::character varying, 'metric_quality_rules'::character varying, 'metric_mapping'::character varying, 'process_phase'::character varying, 'run'::character varying, 'run_event'::character varying, 'sample'::character varying, 'upload'::character varying, 'user'::character varying])::text[])))
);

CREATE TABLE public.audit_logs_2026_07 (
    id bigint DEFAULT nextval('public.audit_logs_id_seq'::regclass) NOT NULL,
    event_time timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    actor character varying(255) NOT NULL,
    action character varying(50) NOT NULL,
    target_type character varying(50) NOT NULL,
    target_id character varying(64),
    before_json jsonb,
    after_json jsonb,
    request_id character varying(64),
    ip_address character varying(45),
    user_agent character varying(255),
    row_hash character varying(64) NOT NULL,
    prev_hash character varying(64),
    workspace_id uuid,
    hash_version smallint DEFAULT 2 NOT NULL,
    CONSTRAINT audit_logs_action_check CHECK (((action)::text = ANY (ARRAY[('create'::character varying)::text, ('update'::character varying)::text, ('delete'::character varying)::text, ('review'::character varying)::text, ('upload'::character varying)::text, ('ingest'::character varying)::text, ('verify'::character varying)::text]))),
    CONSTRAINT audit_logs_hash_version_check CHECK ((hash_version = 2)),
    CONSTRAINT audit_logs_prev_hash_check CHECK (((prev_hash IS NULL) OR (char_length((prev_hash)::text) = 64))),
    CONSTRAINT audit_logs_row_hash_check CHECK ((char_length((row_hash)::text) = 64)),
    CONSTRAINT audit_logs_target_type_check CHECK (((target_type)::text = ANY ((ARRAY['access_request'::character varying, 'assay_result'::character varying, 'curation_action'::character varying, 'data_source'::character varying, 'derived_metric'::character varying, 'ingestion_job'::character varying, 'measurement'::character varying, 'metric'::character varying, 'metric_quality_rules'::character varying, 'metric_mapping'::character varying, 'process_phase'::character varying, 'run'::character varying, 'run_event'::character varying, 'sample'::character varying, 'upload'::character varying, 'user'::character varying])::text[])))
);

CREATE TABLE public.audit_logs_2026_08 (
    id bigint DEFAULT nextval('public.audit_logs_id_seq'::regclass) NOT NULL,
    event_time timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    actor character varying(255) NOT NULL,
    action character varying(50) NOT NULL,
    target_type character varying(50) NOT NULL,
    target_id character varying(64),
    before_json jsonb,
    after_json jsonb,
    request_id character varying(64),
    ip_address character varying(45),
    user_agent character varying(255),
    row_hash character varying(64) NOT NULL,
    prev_hash character varying(64),
    workspace_id uuid,
    hash_version smallint DEFAULT 2 NOT NULL,
    CONSTRAINT audit_logs_action_check CHECK (((action)::text = ANY (ARRAY[('create'::character varying)::text, ('update'::character varying)::text, ('delete'::character varying)::text, ('review'::character varying)::text, ('upload'::character varying)::text, ('ingest'::character varying)::text, ('verify'::character varying)::text]))),
    CONSTRAINT audit_logs_hash_version_check CHECK ((hash_version = 2)),
    CONSTRAINT audit_logs_prev_hash_check CHECK (((prev_hash IS NULL) OR (char_length((prev_hash)::text) = 64))),
    CONSTRAINT audit_logs_row_hash_check CHECK ((char_length((row_hash)::text) = 64)),
    CONSTRAINT audit_logs_target_type_check CHECK (((target_type)::text = ANY ((ARRAY['access_request'::character varying, 'assay_result'::character varying, 'curation_action'::character varying, 'data_source'::character varying, 'derived_metric'::character varying, 'ingestion_job'::character varying, 'measurement'::character varying, 'metric'::character varying, 'metric_quality_rules'::character varying, 'metric_mapping'::character varying, 'process_phase'::character varying, 'run'::character varying, 'run_event'::character varying, 'sample'::character varying, 'upload'::character varying, 'user'::character varying])::text[])))
);

CREATE TABLE public.audit_logs_default (
    id bigint DEFAULT nextval('public.audit_logs_id_seq'::regclass) NOT NULL,
    event_time timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    actor character varying(255) NOT NULL,
    action character varying(50) NOT NULL,
    target_type character varying(50) NOT NULL,
    target_id character varying(64),
    before_json jsonb,
    after_json jsonb,
    request_id character varying(64),
    ip_address character varying(45),
    user_agent character varying(255),
    row_hash character varying(64) NOT NULL,
    prev_hash character varying(64),
    workspace_id uuid,
    hash_version smallint DEFAULT 2 NOT NULL,
    CONSTRAINT audit_logs_action_check CHECK (((action)::text = ANY (ARRAY[('create'::character varying)::text, ('update'::character varying)::text, ('delete'::character varying)::text, ('review'::character varying)::text, ('upload'::character varying)::text, ('ingest'::character varying)::text, ('verify'::character varying)::text]))),
    CONSTRAINT audit_logs_hash_version_check CHECK ((hash_version = 2)),
    CONSTRAINT audit_logs_prev_hash_check CHECK (((prev_hash IS NULL) OR (char_length((prev_hash)::text) = 64))),
    CONSTRAINT audit_logs_row_hash_check CHECK ((char_length((row_hash)::text) = 64)),
    CONSTRAINT audit_logs_target_type_check CHECK (((target_type)::text = ANY ((ARRAY['access_request'::character varying, 'assay_result'::character varying, 'curation_action'::character varying, 'data_source'::character varying, 'derived_metric'::character varying, 'ingestion_job'::character varying, 'measurement'::character varying, 'metric'::character varying, 'metric_quality_rules'::character varying, 'metric_mapping'::character varying, 'process_phase'::character varying, 'run'::character varying, 'run_event'::character varying, 'sample'::character varying, 'upload'::character varying, 'user'::character varying])::text[])))
);

ALTER TABLE ONLY public.audit_logs ATTACH PARTITION public.audit_logs_2026_05 FOR VALUES FROM ('2026-05-01 00:00:00+00') TO ('2026-06-01 00:00:00+00');

ALTER TABLE ONLY public.audit_logs ATTACH PARTITION public.audit_logs_2026_06 FOR VALUES FROM ('2026-06-01 00:00:00+00') TO ('2026-07-01 00:00:00+00');

ALTER TABLE ONLY public.audit_logs ATTACH PARTITION public.audit_logs_2026_07 FOR VALUES FROM ('2026-07-01 00:00:00+00') TO ('2026-08-01 00:00:00+00');

ALTER TABLE ONLY public.audit_logs ATTACH PARTITION public.audit_logs_2026_08 FOR VALUES FROM ('2026-08-01 00:00:00+00') TO ('2026-09-01 00:00:00+00');

ALTER TABLE ONLY public.audit_logs ATTACH PARTITION public.audit_logs_default DEFAULT;

ALTER TABLE ONLY public.audit_logs ALTER COLUMN id SET DEFAULT nextval('public.audit_logs_id_seq'::regclass);

ALTER TABLE ONLY public.audit_chain_head
    ADD CONSTRAINT audit_chain_head_pkey PRIMARY KEY (id);

CREATE INDEX idx_audit_logs_action ON ONLY public.audit_logs USING btree (action);

CREATE INDEX audit_logs_2026_05_action_idx ON public.audit_logs_2026_05 USING btree (action);

CREATE INDEX idx_audit_logs_actor ON ONLY public.audit_logs USING btree (actor);

CREATE INDEX audit_logs_2026_05_actor_idx ON public.audit_logs_2026_05 USING btree (actor);

CREATE INDEX idx_audit_logs_event_time ON ONLY public.audit_logs USING btree (event_time);

CREATE INDEX audit_logs_2026_05_event_time_idx ON public.audit_logs_2026_05 USING btree (event_time);

CREATE INDEX idx_audit_logs_id ON ONLY public.audit_logs USING btree (id);

CREATE INDEX audit_logs_2026_05_id_idx ON public.audit_logs_2026_05 USING btree (id);

CREATE INDEX idx_audit_logs_target ON ONLY public.audit_logs USING btree (target_type, target_id);

CREATE INDEX audit_logs_2026_05_target_type_target_id_idx ON public.audit_logs_2026_05 USING btree (target_type, target_id);

CREATE INDEX idx_audit_logs_workspace_event ON ONLY public.audit_logs USING btree (workspace_id, event_time);

CREATE INDEX audit_logs_2026_05_workspace_id_event_time_idx ON public.audit_logs_2026_05 USING btree (workspace_id, event_time);

CREATE INDEX audit_logs_2026_06_action_idx ON public.audit_logs_2026_06 USING btree (action);

CREATE INDEX audit_logs_2026_06_actor_idx ON public.audit_logs_2026_06 USING btree (actor);

CREATE INDEX audit_logs_2026_06_event_time_idx ON public.audit_logs_2026_06 USING btree (event_time);

CREATE INDEX audit_logs_2026_06_id_idx ON public.audit_logs_2026_06 USING btree (id);

CREATE INDEX audit_logs_2026_06_target_type_target_id_idx ON public.audit_logs_2026_06 USING btree (target_type, target_id);

CREATE INDEX audit_logs_2026_06_workspace_id_event_time_idx ON public.audit_logs_2026_06 USING btree (workspace_id, event_time);

CREATE INDEX audit_logs_2026_07_action_idx ON public.audit_logs_2026_07 USING btree (action);

CREATE INDEX audit_logs_2026_07_actor_idx ON public.audit_logs_2026_07 USING btree (actor);

CREATE INDEX audit_logs_2026_07_event_time_idx ON public.audit_logs_2026_07 USING btree (event_time);

CREATE INDEX audit_logs_2026_07_id_idx ON public.audit_logs_2026_07 USING btree (id);

CREATE INDEX audit_logs_2026_07_target_type_target_id_idx ON public.audit_logs_2026_07 USING btree (target_type, target_id);

CREATE INDEX audit_logs_2026_07_workspace_id_event_time_idx ON public.audit_logs_2026_07 USING btree (workspace_id, event_time);

CREATE INDEX audit_logs_2026_08_action_idx ON public.audit_logs_2026_08 USING btree (action);

CREATE INDEX audit_logs_2026_08_actor_idx ON public.audit_logs_2026_08 USING btree (actor);

CREATE INDEX audit_logs_2026_08_event_time_idx ON public.audit_logs_2026_08 USING btree (event_time);

CREATE INDEX audit_logs_2026_08_id_idx ON public.audit_logs_2026_08 USING btree (id);

CREATE INDEX audit_logs_2026_08_target_type_target_id_idx ON public.audit_logs_2026_08 USING btree (target_type, target_id);

CREATE INDEX audit_logs_2026_08_workspace_id_event_time_idx ON public.audit_logs_2026_08 USING btree (workspace_id, event_time);

CREATE INDEX audit_logs_default_action_idx ON public.audit_logs_default USING btree (action);

CREATE INDEX audit_logs_default_actor_idx ON public.audit_logs_default USING btree (actor);

CREATE INDEX audit_logs_default_event_time_idx ON public.audit_logs_default USING btree (event_time);

CREATE INDEX audit_logs_default_id_idx ON public.audit_logs_default USING btree (id);

CREATE INDEX audit_logs_default_target_type_target_id_idx ON public.audit_logs_default USING btree (target_type, target_id);

CREATE INDEX audit_logs_default_workspace_id_event_time_idx ON public.audit_logs_default USING btree (workspace_id, event_time);

ALTER INDEX public.idx_audit_logs_action ATTACH PARTITION public.audit_logs_2026_05_action_idx;

ALTER INDEX public.idx_audit_logs_actor ATTACH PARTITION public.audit_logs_2026_05_actor_idx;

ALTER INDEX public.idx_audit_logs_event_time ATTACH PARTITION public.audit_logs_2026_05_event_time_idx;

ALTER INDEX public.idx_audit_logs_id ATTACH PARTITION public.audit_logs_2026_05_id_idx;

ALTER INDEX public.idx_audit_logs_target ATTACH PARTITION public.audit_logs_2026_05_target_type_target_id_idx;

ALTER INDEX public.idx_audit_logs_workspace_event ATTACH PARTITION public.audit_logs_2026_05_workspace_id_event_time_idx;

ALTER INDEX public.idx_audit_logs_action ATTACH PARTITION public.audit_logs_2026_06_action_idx;

ALTER INDEX public.idx_audit_logs_actor ATTACH PARTITION public.audit_logs_2026_06_actor_idx;

ALTER INDEX public.idx_audit_logs_event_time ATTACH PARTITION public.audit_logs_2026_06_event_time_idx;

ALTER INDEX public.idx_audit_logs_id ATTACH PARTITION public.audit_logs_2026_06_id_idx;

ALTER INDEX public.idx_audit_logs_target ATTACH PARTITION public.audit_logs_2026_06_target_type_target_id_idx;

ALTER INDEX public.idx_audit_logs_workspace_event ATTACH PARTITION public.audit_logs_2026_06_workspace_id_event_time_idx;

ALTER INDEX public.idx_audit_logs_action ATTACH PARTITION public.audit_logs_2026_07_action_idx;

ALTER INDEX public.idx_audit_logs_actor ATTACH PARTITION public.audit_logs_2026_07_actor_idx;

ALTER INDEX public.idx_audit_logs_event_time ATTACH PARTITION public.audit_logs_2026_07_event_time_idx;

ALTER INDEX public.idx_audit_logs_id ATTACH PARTITION public.audit_logs_2026_07_id_idx;

ALTER INDEX public.idx_audit_logs_target ATTACH PARTITION public.audit_logs_2026_07_target_type_target_id_idx;

ALTER INDEX public.idx_audit_logs_workspace_event ATTACH PARTITION public.audit_logs_2026_07_workspace_id_event_time_idx;

ALTER INDEX public.idx_audit_logs_action ATTACH PARTITION public.audit_logs_2026_08_action_idx;

ALTER INDEX public.idx_audit_logs_actor ATTACH PARTITION public.audit_logs_2026_08_actor_idx;

ALTER INDEX public.idx_audit_logs_event_time ATTACH PARTITION public.audit_logs_2026_08_event_time_idx;

ALTER INDEX public.idx_audit_logs_id ATTACH PARTITION public.audit_logs_2026_08_id_idx;

ALTER INDEX public.idx_audit_logs_target ATTACH PARTITION public.audit_logs_2026_08_target_type_target_id_idx;

ALTER INDEX public.idx_audit_logs_workspace_event ATTACH PARTITION public.audit_logs_2026_08_workspace_id_event_time_idx;

ALTER INDEX public.idx_audit_logs_action ATTACH PARTITION public.audit_logs_default_action_idx;

ALTER INDEX public.idx_audit_logs_actor ATTACH PARTITION public.audit_logs_default_actor_idx;

ALTER INDEX public.idx_audit_logs_event_time ATTACH PARTITION public.audit_logs_default_event_time_idx;

ALTER INDEX public.idx_audit_logs_id ATTACH PARTITION public.audit_logs_default_id_idx;

ALTER INDEX public.idx_audit_logs_target ATTACH PARTITION public.audit_logs_default_target_type_target_id_idx;

ALTER INDEX public.idx_audit_logs_workspace_event ATTACH PARTITION public.audit_logs_default_workspace_id_event_time_idx;

CREATE TRIGGER trg_audit_log_hash_chain BEFORE INSERT ON public.audit_logs FOR EACH ROW EXECUTE FUNCTION public.audit_log_hash_chain();

ALTER TABLE public.audit_logs
    ADD CONSTRAINT audit_logs_workspace_id_fkey FOREIGN KEY (workspace_id) REFERENCES public.workspaces(id) ON DELETE RESTRICT;
