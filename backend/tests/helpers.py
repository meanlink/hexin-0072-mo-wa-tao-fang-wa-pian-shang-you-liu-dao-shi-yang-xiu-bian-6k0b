import random


def joined_curves(gap=0.10, base=5.0, slope=0.15, jitter=0.01, seed=1):
    """近端末端与远端起点只差一个小端差的合格型曲线。"""
    rnd = random.Random(seed)
    near = [round(base + slope * j + rnd.uniform(-jitter, jitter), 4) for j in range(6)]
    far = [round(near[-1] + gap - slope * j + rnd.uniform(-jitter, jitter), 4) for j in range(6)]
    return near, far


def stepped_curves(gap=1.7, base=5.0, slope=0.15, jitter=0.01, seed=2):
    """带明显断阶的曲线，端差大且形状为 stepped。"""
    rnd = random.Random(seed)
    near = [round(base + slope * j + rnd.uniform(-jitter, jitter), 4) for j in range(6)]
    far = [round(near[-1] + gap - slope * j + rnd.uniform(-jitter, jitter), 4) for j in range(6)]
    return near, far


def auth_headers(tokens, username):
    return {"Authorization": f"Bearer {tokens[username]}"}


async def post(client, path, tokens, username, json=None):
    return await client.post(path, headers=auth_headers(tokens, username), json=json)


async def get(client, path, tokens, username):
    return await client.get(path, headers=auth_headers(tokens, username))


def run_jobs(conn):
    """同步执行所有排队作业，返回 (成功数, 失败作业明细)。"""
    from psycopg.types.json import Jsonb
    from core.errors import DomainError
    from domain.tasks import run

    succeeded, failures = 0, []
    while True:
        job = conn.execute(
            "SELECT id, kind, payload FROM jobs WHERE status='queued' ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED"
        ).fetchone()
        if job is None:
            break
        try:
            with conn.transaction():
                result = Jsonb(run(conn, job["kind"], job["payload"], job["id"]))
                conn.execute(
                    "UPDATE jobs SET status='succeeded', result=%s, completed_at=now() WHERE id=%s",
                    (result, job["id"]),
                )
            succeeded += 1
        except DomainError as exc:
            conn.execute(
                "UPDATE jobs SET status='failed', error=%s, completed_at=now() WHERE id=%s",
                (exc.detail, job["id"]),
            )
            failures.append((job["id"], exc.detail))
    return succeeded, failures


async def start_trial(client, tokens, tile="TILE-J2", channel=1, username="operator"):
    resp = await post(client, f"/tile-catalog/{tile}/trials", tokens, username, {"channel": channel})
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


async def trace_pair(client, conn, tokens, trial_id, near, far, username="operator"):
    """登记两端曲线；若当前修订该端已有活动线则先撤，保证同端至多一条活动线。"""
    revision = conn.execute(
        "SELECT revision FROM trim_trials WHERE id=%s", (trial_id,),
    ).fetchone()["revision"]
    for endpoint, points in (("near", near), ("far", far)):
        active = conn.execute(
            "SELECT 1 FROM groove_traces WHERE trial_id=%s AND revision=%s AND endpoint=%s AND state='active'",
            (trial_id, revision, endpoint),
        ).fetchone()
        if active is not None:
            r = await post(client, f"/groove-trials/{trial_id}/withdraw", tokens, username,
                           {"endpoint": endpoint})
            assert r.status_code == 200, r.text
        r = await post(client, f"/groove-trials/{trial_id}/profiles", tokens, username,
                       {"endpoint": endpoint, "points_mm": points})
        assert r.status_code == 201, r.text


async def assess_and_work(client, conn, tokens, trial_id, username="operator"):
    resp = await post(client, f"/groove-trials/{trial_id}/assess", tokens, username)
    assert resp.status_code == 202, resp.text
    return run_jobs(conn)
