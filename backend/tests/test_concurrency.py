import threading

import psycopg
from psycopg.rows import dict_row

from tests.helpers import joined_curves, post, start_trial, trace_pair

NEAR, FAR = joined_curves(gap=0.10, seed=5)


def _fresh_conn(db_url):
    return psycopg.connect(db_url, row_factory=dict_row)


async def test_concurrent_archive_and_withdraw_serialize(client, conn, auth, db_url, clean):
    """归样与撤线并发：FOR UPDATE 行锁决定入账先后，结果只能是二选一的合法终态，
    不允许封存后又被改动、或归样使用了已作废配对。"""
    from domain import scans, trimming

    trial = await start_trial(client, auth)
    await trace_pair(client, conn, auth, trial, NEAR, FAR)
    r = await post(client, f"/groove-trials/{trial}/assess", auth, "operator")
    assert r.status_code == 202
    from tests.helpers import run_jobs
    run_jobs(conn)
    assert conn.execute("SELECT state FROM trim_trials WHERE id=%s", (trial,)).fetchone()["state"] == "checked"

    admin_id = conn.execute("SELECT id FROM users WHERE username='admin'").fetchone()["id"]
    operator_id = conn.execute("SELECT id FROM users WHERE username='operator'").fetchone()["id"]
    outcome = {}
    barrier = threading.Barrier(2)

    def archive():
        barrier.wait()
        c = _fresh_conn(db_url)
        try:
            with c.transaction():
                trimming.archive(c, trial, admin_id)
            outcome["archive"] = 200
        except Exception as exc:  # noqa: BLE001 - 记录两个合法拒绝码
            outcome["archive"] = getattr(exc, "status", 500)
        finally:
            c.close()

    def withdraw():
        barrier.wait()
        c = _fresh_conn(db_url)
        try:
            with c.transaction():
                scans.withdraw(c, trial, "far", operator_id)
            outcome["withdraw"] = 200
        except Exception as exc:  # noqa: BLE001
            outcome["withdraw"] = getattr(exc, "status", 500)
        finally:
            c.close()

    t1 = threading.Thread(target=archive)
    t2 = threading.Thread(target=withdraw)
    t1.start(); t2.start(); t1.join(); t2.join()

    final = conn.execute("SELECT state FROM trim_trials WHERE id=%s", (trial,)).fetchone()["state"]
    if final == "archived":
        # 归样先入账：撤线随后被拒（封存不可变），快照完整且仍引用 passed 配对
        assert outcome["archive"] == 200 and outcome["withdraw"] == 409
        snap = conn.execute(
            "SELECT count(*) AS n FROM archive_pair_snapshots aps JOIN archive_snapshots s "
            "ON aps.snapshot_id=s.id WHERE s.trial_id=%s", (trial,)).fetchone()["n"]
        assert snap == 1
        assert conn.execute(
            "SELECT count(*) AS n FROM trace_pairs WHERE trial_id=%s AND state='passed'", (trial,),
        ).fetchone()["n"] == 1
    else:
        # 撤线先入账：归样被拒（已无全过配对），试样回到 recording，无封存快照
        assert final == "recording"
        assert outcome["withdraw"] == 200 and outcome["archive"] in (409, 403)
        assert conn.execute(
            "SELECT count(*) AS n FROM archive_snapshots WHERE trial_id=%s", (trial,)).fetchone()["n"] == 0
        assert conn.execute(
            "SELECT count(*) AS n FROM trace_pairs WHERE trial_id=%s AND state='superseded'", (trial,),
        ).fetchone()["n"] == 1
