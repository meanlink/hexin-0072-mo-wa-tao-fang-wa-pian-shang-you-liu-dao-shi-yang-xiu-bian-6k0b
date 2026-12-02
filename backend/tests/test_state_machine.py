import pytest

from core.errors import DomainError


def _seed_pair(conn, trial_id, revision, state):
    job = conn.execute("INSERT INTO jobs(kind,payload) VALUES ('x','{}'::jsonb) RETURNING id").fetchone()
    near = conn.execute(
        "INSERT INTO groove_traces(trial_id,revision,endpoint,points_mm,recorded_by) "
        "VALUES (%s,%s,'near',ARRAY[1,2,3,4,5,6]::float8[],1) RETURNING id",
        (trial_id, revision),
    ).fetchone()["id"]
    far = conn.execute(
        "INSERT INTO groove_traces(trial_id,revision,endpoint,points_mm,recorded_by) "
        "VALUES (%s,%s,'far',ARRAY[1,2,3,4,5,6]::float8[],1) RETURNING id",
        (trial_id, revision),
    ).fetchone()["id"]
    if state == "pending":
        conn.execute(
            "INSERT INTO trace_pairs(trial_id,revision,near_trace_id,far_trace_id,job_id) "
            "VALUES (%s,%s,%s,%s,%s)", (trial_id, revision, near, far, job["id"]),
        )
        return
    conn.execute(
        "INSERT INTO trace_pairs(trial_id,revision,near_trace_id,far_trace_id,state,job_id,shape,"
        "measured_gap,target_gap,gap_ok,embedding_x,embedding_y,decided_at) "
        "VALUES (%s,%s,%s,%s,%s,%s,'joined',0.2,0.45,true,0.1,0.2,now())",
        (trial_id, revision, near, far, state, job["id"]),
    )


@pytest.fixture()
def trial(db_url, conn, clean):
    row = conn.execute(
        "INSERT INTO trim_trials(tile_code,channel,owner) VALUES ('TILE-J2',1,1) RETURNING *"
    ).fetchone()
    return row["id"]


def test_refresh_state_branches(db_url, conn, trial):
    from domain import trials
    key = trial
    # 无配对 → recording
    assert trials.refresh_state(conn, key, 1) == "recording"
    # 待判 → queued
    _seed_pair(conn, key, 1, "pending")
    assert trials.refresh_state(conn, key, 1) == "queued"
    # 判通过 → checked（全过才待归样）
    conn.execute("UPDATE trace_pairs SET state='passed', shape='joined', measured_gap=0.2, "
                 "target_gap=0.45, gap_ok=true, embedding_x=0.1, embedding_y=0.2, decided_at=now() "
                 "WHERE trial_id=%s AND revision=1", (key,))
    assert trials.refresh_state(conn, key, 1) == "checked"
    # 判失败 → needs_trim（全没过才待修边）
    conn.execute("UPDATE trace_pairs SET state='failed' WHERE trial_id=%s AND revision=1", (key,))
    assert trials.refresh_state(conn, key, 1) == "needs_trim"


def test_refresh_state_mixed_verdicts_means_retrace(db_url, conn, trial):
    from domain import trials
    key = trial
    # 业务上同修订只有一个有效配对；这里临时放宽唯一索引，
    # 直接验证汇总函数对“有过有不过”状态集合给出 retrace
    conn.execute("DROP INDEX active_pair_per_revision")
    job = conn.execute("INSERT INTO jobs(kind,payload) VALUES ('x','{}'::jsonb) RETURNING id").fetchone()["id"]
    near = conn.execute(
        "INSERT INTO groove_traces(trial_id,revision,endpoint,points_mm,recorded_by) "
        "VALUES (%s,1,'near',ARRAY[1,2,3,4,5,6]::float8[],1) RETURNING id", (key,),
    ).fetchone()["id"]
    far = conn.execute(
        "INSERT INTO groove_traces(trial_id,revision,endpoint,points_mm,recorded_by) "
        "VALUES (%s,1,'far',ARRAY[1,2,3,4,5,6]::float8[],1) RETURNING id", (key,),
    ).fetchone()["id"]
    for verdict in ("passed", "failed"):
        conn.execute(
            "INSERT INTO trace_pairs(trial_id,revision,near_trace_id,far_trace_id,state,job_id,shape,"
            "measured_gap,target_gap,gap_ok,embedding_x,embedding_y,decided_at) "
            "VALUES (%s,1,%s,%s,%s,%s,'joined',0.2,0.45,true,0.1,0.2,now())",
            (key, near, far, verdict, job),
        )
    assert trials.refresh_state(conn, key, 1) == "retrace"
    # 待判与已决并存时以 queued 为准（还有分数没回来）
    conn.execute(
        "INSERT INTO trace_pairs(trial_id,revision,near_trace_id,far_trace_id,job_id) "
        "VALUES (%s,1,%s,%s,%s)", (key, near, far, job),
    )
    assert trials.refresh_state(conn, key, 1) == "queued"
    # 清理人造数据并恢复业务唯一索引，避免污染后续测试
    conn.execute("TRUNCATE trace_pairs")
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS active_pair_per_revision "
        "ON trace_pairs(trial_id,revision) WHERE state<>'superseded'"
    )


def test_find_missing_and_owner_guard(db_url, conn, trial):
    from domain import trials
    with pytest.raises(DomainError) as exc:
        trials.find(conn, 99999, lock=True)
    assert exc.value.status == 404
    # 归样封存后任何写操作都被挡
    conn.execute("UPDATE trim_trials SET state='archived' WHERE id=%s", (trial,))
    with pytest.raises(DomainError) as exc:
        trials.require_owner(conn, trial, 1)
    assert exc.value.status == 409 and "sealed" in exc.value.detail
