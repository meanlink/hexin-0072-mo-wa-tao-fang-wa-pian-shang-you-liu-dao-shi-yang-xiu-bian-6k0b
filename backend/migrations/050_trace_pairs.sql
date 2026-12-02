-- 同槽反复描线：曲线（trace）、交叉配对（pair）、归样封存（archive snapshots）
-- 复描不占修边次数：revision 仅由修边推进，放宽到 1..6（初次 + 最多 5 次修边）
ALTER TABLE trim_trials DROP CONSTRAINT trim_trials_revision_check;
ALTER TABLE trim_trials ADD CONSTRAINT trim_trials_revision_check CHECK(revision BETWEEN 1 AND 6);
ALTER TABLE trim_trials DROP CONSTRAINT trim_trials_state_check;
ALTER TABLE trim_trials ADD CONSTRAINT trim_trials_state_check
    CHECK(state IN ('recording','queued','needs_trim','retrace','checked','archived'));

-- 一条曲线 = 某槽某次修订下某一端的一次描线；重描/撤线只把当前记录置 superseded，历史不可变
CREATE TABLE groove_traces(
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    trial_id bigint NOT NULL REFERENCES trim_trials(id),
    revision smallint NOT NULL CHECK(revision BETWEEN 1 AND 6),
    endpoint text NOT NULL CHECK(endpoint IN ('near','far')),
    points_mm double precision[] NOT NULL CHECK(cardinality(points_mm)=6),
    state text NOT NULL DEFAULT 'active' CHECK(state IN ('active','superseded')),
    recorded_by bigint NOT NULL REFERENCES users(id),
    created_at timestamptz NOT NULL DEFAULT now(),
    superseded_at timestamptz
);
-- 同一修订的同一端点至多一条当前曲线（反复描线时旧线先作废）
CREATE UNIQUE INDEX active_trace_endpoint ON groove_traces(trial_id,revision,endpoint) WHERE state='active';

-- 两端齐了才交叉配对；逐对判分，判定结果随配对保存
CREATE TABLE trace_pairs(
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    trial_id bigint NOT NULL REFERENCES trim_trials(id),
    revision smallint NOT NULL CHECK(revision BETWEEN 1 AND 6),
    near_trace_id bigint NOT NULL REFERENCES groove_traces(id),
    far_trace_id bigint NOT NULL REFERENCES groove_traces(id),
    state text NOT NULL DEFAULT 'pending' CHECK(state IN ('pending','passed','failed','superseded')),
    job_id bigint REFERENCES jobs(id),
    shape text CHECK(shape IS NULL OR shape IN ('joined','stepped')),
    measured_gap double precision CHECK(measured_gap IS NULL OR measured_gap>=0),
    target_gap double precision CHECK(target_gap IS NULL OR target_gap>=0),
    gap_ok boolean,
    embedding_x double precision,
    embedding_y double precision,
    decided_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    CHECK(near_trace_id<>far_trace_id),
    -- pending 必须挂着作业且没有判分
    CHECK(state<>'pending' OR (job_id IS NOT NULL AND shape IS NULL AND decided_at IS NULL)),
    -- 已判分的配对必须有完整判分
    CHECK(state NOT IN ('passed','failed') OR (shape IS NOT NULL AND measured_gap IS NOT NULL
          AND target_gap IS NOT NULL AND gap_ok IS NOT NULL AND embedding_x IS NOT NULL
          AND embedding_y IS NOT NULL AND decided_at IS NOT NULL))
);
-- 同一修订至多一个待判/有效配对；作废配对可留多条历史
CREATE UNIQUE INDEX active_pair_per_revision ON trace_pairs(trial_id,revision) WHERE state<>'superseded';

-- 修边记录不再依赖旧版 flow_predictions；original_revision 仅作普通列保留
ALTER TABLE trimming_notes DROP CONSTRAINT trimming_notes_trial_id_original_revision_fkey;

-- 归样即封存：快照配对判定及其所用的两条曲线，之后任何变动都改不到封存内容
CREATE TABLE archive_snapshots(
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    trial_id bigint NOT NULL UNIQUE REFERENCES trim_trials(id),
    revision smallint NOT NULL,
    pair_count smallint NOT NULL CHECK(pair_count>=1),
    archived_by bigint NOT NULL REFERENCES users(id),
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE archive_pair_snapshots(
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    snapshot_id bigint NOT NULL REFERENCES archive_snapshots(id),
    pair_id bigint NOT NULL,
    revision smallint NOT NULL,
    near_trace_id bigint NOT NULL,
    far_trace_id bigint NOT NULL,
    near_points double precision[] NOT NULL CHECK(cardinality(near_points)=6),
    far_points double precision[] NOT NULL CHECK(cardinality(far_points)=6),
    shape text NOT NULL CHECK(shape IN ('joined','stepped')),
    measured_gap double precision NOT NULL,
    target_gap double precision NOT NULL,
    gap_ok boolean NOT NULL,
    embedding_x double precision NOT NULL,
    embedding_y double precision NOT NULL,
    decided_at timestamptz NOT NULL
);
