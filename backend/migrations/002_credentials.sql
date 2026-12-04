-- 巡查记录、续用凭据与模型版本治理（Solo-BingwuYear-11）
-- 钢筘毛刺只在巡查时查验；巡查批次同时承载晚到记录与补证/更正样本。

CREATE TABLE patrol_batches (
    id uuid PRIMARY KEY,
    seq bigint GENERATED ALWAYS AS IDENTITY,
    name text NOT NULL UNIQUE,
    kind text NOT NULL DEFAULT 'patrol'
        CHECK (kind IN ('patrol', 'supplement', 'correction')),
    checksum char(64) NOT NULL,
    record_count integer NOT NULL CHECK (record_count BETWEEN 1 AND 5000),
    rows jsonb NOT NULL CHECK (jsonb_typeof(rows) = 'array'),
    summary jsonb NOT NULL,
    created_by uuid REFERENCES users(id),
    received_at timestamptz NOT NULL DEFAULT now(),
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE patrol_records (
    id uuid PRIMARY KEY,
    batch_id uuid NOT NULL REFERENCES patrol_batches(id) ON DELETE CASCADE,
    seq_in_batch integer NOT NULL,
    reed_id text NOT NULL,
    loom text,
    hours double precision NOT NULL CHECK (hours BETWEEN 0.1 AND 5000),
    patrol_no integer,
    burr_found integer NOT NULL CHECK (burr_found IN (0, 1)),
    correction_for text,
    fields jsonb NOT NULL DEFAULT '{}'::jsonb,
    observed_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX patrol_records_reed ON patrol_records (reed_id);
CREATE INDEX patrol_records_batch ON patrol_records (batch_id, seq_in_batch);
CREATE INDEX patrol_batches_seq ON patrol_batches (seq);

-- 每个获批运行对应一个“凭据模型版本”，冻结原留出样本与拟合参数，
-- 供晚到/更正记录在原留出样本上复评门槛。
CREATE TABLE credential_versions (
    run_id uuid PRIMARY KEY REFERENCES runs(id),
    dataset_id uuid NOT NULL REFERENCES datasets(id),
    status text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'halted')),
    threshold double precision NOT NULL DEFAULT 0.12,
    approved_gain double precision NOT NULL,
    holdout_ids jsonb NOT NULL CHECK (jsonb_typeof(holdout_ids) = 'array'),
    model_artifact jsonb NOT NULL,
    rechecks jsonb NOT NULL DEFAULT '[]'::jsonb,
    halt_batch_id uuid REFERENCES patrol_batches(id),
    halt_gain double precision,
    halt_reason text,
    halted_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX credential_versions_status ON credential_versions (status);

-- 续用凭据：按获批模型给出的条件剩余中位时数开给具体钢筘。
CREATE TABLE reed_credentials (
    id uuid PRIMARY KEY,
    code text NOT NULL UNIQUE,
    run_id uuid NOT NULL REFERENCES runs(id),
    dataset_id uuid NOT NULL REFERENCES datasets(id),
    reed_id text NOT NULL,
    loom text,
    scheduled_hours double precision NOT NULL CHECK (scheduled_hours > 0),
    state text NOT NULL DEFAULT 'issued'
        CHECK (state IN ('issued', 'awaiting_recheck', 'signed', 'returned')),
    original_estimate jsonb NOT NULL,
    evidence_batch_id uuid REFERENCES patrol_batches(id),
    recheck jsonb,
    signing_basis jsonb,
    sign_note text,
    issued_by uuid NOT NULL REFERENCES users(id),
    issued_at timestamptz NOT NULL DEFAULT now(),
    signed_by uuid REFERENCES users(id),
    signed_at timestamptz,
    return_reason text,
    replacement_of uuid REFERENCES reed_credentials(id),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (run_id, reed_id)
);

CREATE INDEX reed_credentials_state ON reed_credentials (state, created_at, id);
CREATE INDEX reed_credentials_reed ON reed_credentials (reed_id);
CREATE INDEX reed_credentials_run ON reed_credentials (run_id);
CREATE INDEX reed_credentials_evidence ON reed_credentials (evidence_batch_id);
