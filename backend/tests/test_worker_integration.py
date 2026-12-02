from tests.helpers import joined_curves, post, start_trial, trace_pair

NEAR, FAR = joined_curves(gap=0.12, seed=7)


def _drain_worker():
    """用真实 worker 的单周期函数（独立连接）把队列抽干。"""
    from core import queue_worker

    processed = 0
    while queue_worker.perform_one():
        processed += 1
    return processed


async def test_real_worker_processes_assessment(client, conn, auth, clean):
    trial = await start_trial(client, auth)
    await trace_pair(client, conn, auth, trial, NEAR, FAR)
    r = await post(client, f"/groove-trials/{trial}/assess", auth, "operator")
    assert r.status_code == 202
    # 真实 worker 独立连接取作业并判分
    assert _drain_worker() == 1
    assert conn.execute("SELECT state FROM trim_trials WHERE id=%s", (trial,)).fetchone()["state"] == "checked"
    job = conn.execute("SELECT status, result FROM jobs ORDER BY id DESC LIMIT 1").fetchone()
    assert job["status"] == "succeeded" and job["result"]["verdict"] == "passed"
    # 队列已空，再抽一次返回 False
    assert _drain_worker() == 0


async def test_real_worker_rejects_stale_job_across_connections(client, conn, auth, clean):
    trial = await start_trial(client, auth)
    await trace_pair(client, conn, auth, trial, NEAR, FAR)
    r = await post(client, f"/groove-trials/{trial}/assess", auth, "operator")
    old_job = r.json()["job"]["id"]
    # 曲线变动使配对作废；worker 用独立连接处理迟到旧作业
    r = await post(client, f"/groove-trials/{trial}/withdraw", auth, "operator", {"endpoint": "far"})
    assert r.status_code == 200
    assert _drain_worker() == 1
    job = conn.execute("SELECT status, error FROM jobs WHERE id=%s", (old_job,)).fetchone()
    assert job["status"] == "failed" and "superseded" in job["error"]
    assert conn.execute("SELECT state FROM trim_trials WHERE id=%s", (trial,)).fetchone()["state"] == "recording"
    assert conn.execute(
        "SELECT count(*) AS n FROM trace_pairs WHERE trial_id=%s AND state='superseded'", (trial,),
    ).fetchone()["n"] == 1
