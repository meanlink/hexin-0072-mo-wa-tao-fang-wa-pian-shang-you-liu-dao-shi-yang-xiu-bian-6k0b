from core.errors import DomainError
from domain import manifold, tiles, trials


def assess(conn, key, revision=None, job_id=None):
    """对一个交叉配对逐对判分：同批标样跑模型，并独立验证端差。

    曲线一旦变动，配对即作废、判分失效；晚回的旧作业不能放行任何结果。
    """
    entry = trials.find(conn, key, lock=True)
    pair = conn.execute(
        "SELECT * FROM trace_pairs WHERE trial_id=%s AND (%s IS NULL OR revision=%s) "
        "AND state<>'superseded' ORDER BY revision DESC LIMIT 1",
        (key, revision, revision),
    ).fetchone()
    if pair is None:
        raise DomainError(409, "Pair was withdrawn or superseded; its score can no longer be accepted")
    if pair["state"] != "pending":
        raise DomainError(409, "This pair has already been scored")
    if job_id is not None and pair["job_id"] != job_id:
        raise DomainError(409, "Stale scoring job: a newer curve version exists")

    reference = conn.execute("SELECT * FROM flow_examples ORDER BY code LIMIT 240").fetchall()
    if len(reference) < 18 or len({r["outcome"] for r in reference}) < 2:
        raise DomainError(409, "Both types of channel flow examples are required")

    near_row = conn.execute(
        "SELECT * FROM groove_traces WHERE id=%s AND state='active'", (pair["near_trace_id"],),
    ).fetchone()
    far_row = conn.execute(
        "SELECT * FROM groove_traces WHERE id=%s AND state='active'", (pair["far_trace_id"],),
    ).fetchone()
    if near_row is None or far_row is None:
        raise DomainError(409, "A curve of this pair was withdrawn; score cannot be accepted")

    near, far = near_row["points_mm"], far_row["points_mm"]
    shape, coords = manifold.fit(reference, near, far)
    gap = abs(near[-1] - far[0])
    spec = tiles.channel(conn, entry["tile_code"], entry["channel"])
    target = spec["target_gap_mm"]
    gap_ok = gap <= target
    verdict = "passed" if shape == "joined" and gap_ok else "failed"
    conn.execute(
        "UPDATE trace_pairs SET state=%s, shape=%s, measured_gap=%s, target_gap=%s, gap_ok=%s, "
        "embedding_x=%s, embedding_y=%s, decided_at=now() WHERE id=%s",
        (verdict, shape, gap, target, gap_ok, coords[0], coords[1], pair["id"]),
    )
    state = trials.refresh_state(conn, key, pair["revision"])
    return {
        "trial_id": key, "pair_id": pair["id"], "revision": pair["revision"],
        "class": shape, "measured_gap": gap, "target_gap": target, "gap_ok": gap_ok,
        "verdict": verdict, "points": coords, "state": state, "training_rows": len(reference),
    }
