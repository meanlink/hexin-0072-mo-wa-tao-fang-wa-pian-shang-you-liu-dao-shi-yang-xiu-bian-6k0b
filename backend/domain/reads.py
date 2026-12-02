from domain.trials import find


def trace(conn, key):
    """查样：返回曲线全史、逐对判定（含所用曲线 ID）以及归样封存快照。"""
    trial = find(conn, key)
    traces = conn.execute(
        "SELECT * FROM groove_traces WHERE trial_id=%s ORDER BY revision, endpoint, id", (key,),
    ).fetchall()
    pairs = conn.execute(
        "SELECT * FROM trace_pairs WHERE trial_id=%s ORDER BY revision, id", (key,),
    ).fetchall()
    notes = conn.execute(
        "SELECT * FROM trimming_notes WHERE trial_id=%s ORDER BY original_revision", (key,),
    ).fetchall()
    snapshot = conn.execute(
        "SELECT * FROM archive_snapshots WHERE trial_id=%s", (key,),
    ).fetchone()
    archived_pairs = []
    if snapshot is not None:
        archived_pairs = conn.execute(
            "SELECT * FROM archive_pair_snapshots WHERE snapshot_id=%s ORDER BY id", (snapshot["id"],),
        ).fetchall()
    return {
        "trial": trial,
        "traces": traces,
        "pairs": pairs,
        "notes": notes,
        "archive_snapshot": snapshot,
        "archived_pairs": archived_pairs,
    }
