from tests.helpers import (
    assess_and_work, get, joined_curves, post, run_jobs, start_trial,
    stepped_curves, trace_pair,
)

NEAR_JOIN, FAR_JOIN = joined_curves(gap=0.10, seed=11)
NEAR_STEP, FAR_STEP = stepped_curves(gap=1.7, seed=22)
# 端差超限（槽允许 0.45）但形状可能判 joined 的组合
NEAR_WIDE, FAR_WIDE = joined_curves(gap=1.2, seed=33)


def _pair_state(conn, trial_id):
    return [r["state"] for r in conn.execute(
        "SELECT state FROM trace_pairs WHERE trial_id=%s AND state<>'superseded' ORDER BY id", (trial_id,),
    ).fetchall()]


async def test_pairing_requires_both_ends(client, conn, auth, clean):
    trial = await start_trial(client, auth)
    # 只有近端不能配对
    r = await post(client, f"/groove-trials/{trial}/profiles", auth, "operator",
             {"endpoint": "near", "points_mm": NEAR_JOIN})
    assert r.status_code == 201
    r = await post(client, f"/groove-trials/{trial}/assess", auth, "operator")
    assert r.status_code == 409 and "Both near and far" in r.json()["detail"]
    # 两端齐了才接受
    r = await post(client, f"/groove-trials/{trial}/profiles", auth, "operator",
             {"endpoint": "far", "points_mm": FAR_JOIN})
    assert r.status_code == 201
    r = await post(client, f"/groove-trials/{trial}/assess", auth, "operator")
    assert r.status_code == 202


async def test_all_pass_becomes_checked_and_archive_seals(client, conn, auth, clean):
    trial = await start_trial(client, auth)
    await trace_pair(client, conn, auth, trial, NEAR_JOIN, FAR_JOIN)
    ok, failed = await assess_and_work(client, conn, auth, trial)
    assert (ok, failed) == (1, [])
    row = conn.execute("SELECT state FROM trim_trials WHERE id=%s", (trial,)).fetchone()
    assert row["state"] == "checked"
    pair = conn.execute("SELECT * FROM trace_pairs WHERE trial_id=%s", (trial,)).fetchone()
    assert pair["state"] == "passed" and pair["gap_ok"] is True and pair["shape"] == "joined"

    # 非管理员/本人不能归样
    r = await post(client, f"/groove-trials/{trial}/archive", auth, "operator")
    assert r.status_code == 403
    # 管理员独立归样
    r = await post(client, f"/groove-trials/{trial}/archive", auth, "admin")
    assert r.status_code == 200, r.text
    assert r.json()["pairs"] == 1
    assert conn.execute("SELECT state FROM trim_trials WHERE id=%s", (trial,)).fetchone()["state"] == "archived"

    # 归样封存：快照里保留逐对判定和所用曲线，且封存后曲线不可改
    snap = conn.execute("SELECT * FROM archive_pair_snapshots WHERE snapshot_id IN "
                        "(SELECT id FROM archive_snapshots WHERE trial_id=%s)", (trial,)).fetchall()
    assert len(snap) == 1 and snap[0]["near_points"] == NEAR_JOIN and snap[0]["far_points"] == FAR_JOIN
    r = await post(client, f"/groove-trials/{trial}/profiles", auth, "operator",
             {"endpoint": "near", "points_mm": NEAR_JOIN})
    assert r.status_code == 409 and "sealed" in r.json()["detail"]

    # 查样接口能核对逐对判定和归样所用曲线
    report = (await get(client, f"/groove-trials/{trial}", auth, "viewer")).json()
    assert report["archive_snapshot"]["pair_count"] == 1
    assert report["archived_pairs"][0]["shape"] == "joined"
    assert report["pairs"][0]["measured_gap"] == snap[0]["measured_gap"]


async def test_all_fail_becomes_needs_trim_and_trim_opens_revision(client, conn, auth, clean):
    trial = await start_trial(client, auth)
    await trace_pair(client, conn, auth, trial, NEAR_STEP, FAR_STEP)
    ok, failed = await assess_and_work(client, conn, auth, trial)
    assert ok == 1 and failed == []
    assert conn.execute("SELECT state FROM trim_trials WHERE id=%s", (trial,)).fetchone()["state"] == "needs_trim"
    pair = conn.execute("SELECT * FROM trace_pairs WHERE trial_id=%s", (trial,)).fetchone()
    assert pair["state"] == "failed" and pair["gap_ok"] is False

    # 待修边状态不能直接补描，必须先修边
    r = await post(client, f"/groove-trials/{trial}/profiles", auth, "operator",
             {"endpoint": "near", "points_mm": NEAR_JOIN})
    assert r.status_code == 409 and "trimmed" in r.json()["detail"].lower()

    # 样签必须与本片一致：对照片 TILE-K7 的签报无法记入
    r = await post(client, f"/groove-trials/{trial}/trim", auth, "operator",
             {"tile_code": "TILE-K7", "trim_tag": "TRIM-9"})
    assert r.status_code == 409
    r = await post(client, f"/groove-trials/{trial}/trim", auth, "operator",
             {"tile_code": "TILE-J2", "trim_tag": "TRIM-2"})
    assert r.status_code == 201, r.text
    row = conn.execute("SELECT * FROM trim_trials WHERE id=%s", (trial,)).fetchone()
    assert row["revision"] == 2 and row["state"] == "recording"

    # 修边后用合格曲线复描归样
    await trace_pair(client, conn, auth, trial, NEAR_JOIN, FAR_JOIN)
    await assess_and_work(client, conn, auth, trial)
    assert conn.execute("SELECT state FROM trim_trials WHERE id=%s", (trial,)).fetchone()["state"] == "checked"


async def test_mixed_verdicts_become_retrace_then_pass(client, conn, auth, clean):
    # 第一对：端差超限 → failed（全不过 → needs_trim → 修边进入 rev2）
    trial = await start_trial(client, auth)
    await trace_pair(client, conn, auth, trial, NEAR_WIDE, FAR_WIDE)
    await assess_and_work(client, conn, auth, trial)
    assert conn.execute("SELECT state FROM trim_trials WHERE id=%s", (trial,)).fetchone()["state"] == "needs_trim"
    await post(client, f"/groove-trials/{trial}/trim", auth, "operator",
         {"tile_code": "TILE-J2", "trim_tag": "TRIM-2"})

    # rev2 先判一对合格 → checked
    await trace_pair(client, conn, auth, trial, NEAR_JOIN, FAR_JOIN)
    await assess_and_work(client, conn, auth, trial)
    assert conn.execute("SELECT state FROM trim_trials WHERE id=%s", (trial,)).fetchone()["state"] == "checked"

    # 老师在待归样状态撤掉远端重描一条断阶线：复描不占修边次数（revision 不变）
    r = await post(client, f"/groove-trials/{trial}/withdraw", auth, "operator", {"endpoint": "far"})
    assert r.status_code == 200 and r.json()["trial_state"] == "recording"
    assert conn.execute("SELECT revision FROM trim_trials WHERE id=%s", (trial,)).fetchone()["revision"] == 2
    await post(client, f"/groove-trials/{trial}/profiles", auth, "operator",
         {"endpoint": "far", "points_mm": FAR_STEP})
    await assess_and_work(client, conn, auth, trial)
    state = conn.execute("SELECT state FROM trim_trials WHERE id=%s", (trial,)).fetchone()["state"]
    # 历史配对作废后只剩新一对；这里新一对失败 → needs_trim
    assert state == "needs_trim"
    assert conn.execute(
        "SELECT count(*) AS n FROM trace_pairs WHERE trial_id=%s AND state='superseded'", (trial,),
    ).fetchone()["n"] == 1


async def test_withdraw_keeps_other_end_and_repeated_tracing_keeps_history(client, conn, auth, clean):
    trial = await start_trial(client, auth)
    await trace_pair(client, conn, auth, trial, NEAR_JOIN, FAR_JOIN)
    # 撤近端：远端照旧保留
    r = await post(client, f"/groove-trials/{trial}/withdraw", auth, "operator", {"endpoint": "near"})
    assert r.status_code == 200
    traces = conn.execute(
        "SELECT endpoint, state FROM groove_traces WHERE trial_id=%s ORDER BY id", (trial,),
    ).fetchall()
    assert {"endpoint": "near", "state": "superseded"} in [dict(t) for t in traces]
    far = [t for t in traces if t["endpoint"] == "far"][0]
    assert far["state"] == "active"
    # 撤一个不存在的当前线 → 404
    r = await post(client, f"/groove-trials/{trial}/withdraw", auth, "operator", {"endpoint": "near"})
    assert r.status_code == 404

    # 反复描线：同端旧线作废、历史保留，活动线始终只有一条
    await post(client, f"/groove-trials/{trial}/profiles", auth, "operator",
         {"endpoint": "near", "points_mm": NEAR_JOIN})
    near2 = [v + 0.02 for v in NEAR_JOIN]
    await post(client, f"/groove-trials/{trial}/profiles", auth, "operator",
         {"endpoint": "near", "points_mm": near2})
    active = conn.execute(
        "SELECT count(*) AS n FROM groove_traces WHERE trial_id=%s AND endpoint='near' AND state='active'",
        (trial,),
    ).fetchone()["n"]
    history = conn.execute(
        "SELECT count(*) AS n FROM groove_traces WHERE trial_id=%s AND endpoint='near'", (trial,),
    ).fetchone()["n"]
    assert active == 1 and history == 3


async def test_stale_job_score_is_rejected_after_curve_change(client, conn, auth, clean):
    trial = await start_trial(client, auth)
    await trace_pair(client, conn, auth, trial, NEAR_JOIN, FAR_JOIN)
    # 入队判分但先不跑 worker
    r = await post(client, f"/groove-trials/{trial}/assess", auth, "operator")
    assert r.status_code == 202
    old_job = r.json()["job"]["id"]
    # 曲线变动：配对作废（旧作业还在队列里）
    r = await post(client, f"/groove-trials/{trial}/withdraw", auth, "operator", {"endpoint": "far"})
    assert r.status_code == 200
    succeeded, failures = run_jobs(conn)
    assert succeeded == 0 and len(failures) == 1 and failures[0][0] == old_job
    # 晚回的旧分没有放行：试样回到 recording，无有效配对
    assert conn.execute("SELECT state FROM trim_trials WHERE id=%s", (trial,)).fetchone()["state"] == "recording"
    assert _pair_state(conn, trial) == []

    # 重新描线、重新配对，新作业正常判分
    await post(client, f"/groove-trials/{trial}/profiles", auth, "operator",
         {"endpoint": "far", "points_mm": FAR_JOIN})
    succeeded, failures = await assess_and_work(client, conn, auth, trial)
    assert succeeded == 1 and failures == []
    assert conn.execute("SELECT state FROM trim_trials WHERE id=%s", (trial,)).fetchone()["state"] == "checked"


async def test_trim_limit_is_five_and_retrace_does_not_consume_it(client, conn, auth, clean):
    trial = await start_trial(client, auth)
    # 连续 5 次：断阶失败 → 修边，revision 推进到 6
    for i in range(5):
        await trace_pair(client, conn, auth, trial, NEAR_STEP, FAR_STEP)
        await assess_and_work(client, conn, auth, trial)
        assert conn.execute(
            "SELECT state FROM trim_trials WHERE id=%s", (trial,)).fetchone()["state"] == "needs_trim"
        r = await post(client, f"/groove-trials/{trial}/trim", auth, "operator",
                 {"tile_code": "TILE-J2", "trim_tag": f"TRIM-{i+2}"})
        assert r.status_code == 201, r.text
    row = conn.execute("SELECT revision FROM trim_trials WHERE id=%s", (trial,)).fetchone()
    assert row["revision"] == 6
    # 第 6 次修边被拒
    await trace_pair(client, conn, auth, trial, NEAR_STEP, FAR_STEP)
    await assess_and_work(client, conn, auth, trial)
    r = await post(client, f"/groove-trials/{trial}/trim", auth, "operator",
             {"tile_code": "TILE-J2", "trim_tag": "TRIM-99"})
    assert r.status_code == 409 and "limit" in r.json()["detail"]

    # 达到修边上限后，待修边状态下描线与撤线都被锁定（失败曲线留作修边依据）
    for endpoint in ("near", "far"):
        r = await post(client, f"/groove-trials/{trial}/withdraw", auth, "operator",
                       {"endpoint": endpoint})
        assert r.status_code == 409 and "trimmed" in r.json()["detail"].lower()
    r = await post(client, f"/groove-trials/{trial}/profiles", auth, "operator",
             {"endpoint": "near", "points_mm": NEAR_JOIN})
    assert r.status_code == 409 and "trimmed" in r.json()["detail"].lower()
    # revision 仍停在 6：此前所有撤线/重描都没有消耗修边次数，revision 只随 5 次修边推进
    assert conn.execute("SELECT revision FROM trim_trials WHERE id=%s", (trial,)).fetchone()["revision"] == 6


async def test_queued_withdraw_invalidates_pair_and_permissions(client, conn, auth, clean):
    trial = await start_trial(client, auth)
    await trace_pair(client, conn, auth, trial, NEAR_JOIN, FAR_JOIN)
    await post(client, f"/groove-trials/{trial}/assess", auth, "operator")
    # viewer 不能描线/撤线
    r = await post(client, f"/groove-trials/{trial}/withdraw", auth, "viewer", {"endpoint": "near"})
    assert r.status_code == 403
    # 非本人（admin 不是 owner）不能改曲线
    r = await post(client, f"/groove-trials/{trial}/withdraw", auth, "admin", {"endpoint": "near"})
    assert r.status_code == 403
    # 排队中允许撤线，在途作业随后判失败
    r = await post(client, f"/groove-trials/{trial}/withdraw", auth, "operator", {"endpoint": "near"})
    assert r.status_code == 200
    succeeded, failures = run_jobs(conn)
    assert succeeded == 0 and len(failures) == 1
    assert conn.execute("SELECT state FROM trim_trials WHERE id=%s", (trial,)).fetchone()["state"] == "recording"
