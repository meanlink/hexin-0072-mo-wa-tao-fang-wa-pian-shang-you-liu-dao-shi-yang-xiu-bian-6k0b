from core.errors import DomainError
from domain import tiles, trials


def note(conn, key, item, actor):
    """登记修边并开启下一修订；只有全不过（needs_trim）才能修，且受 5 次上限约束。

    复描（补描/撤线后重判）不推进 revision，因此不占修边次数。
    """
    trial = trials.require_owner(conn, key, actor)
    if trial["state"] != "needs_trim":
        raise DomainError(409, "Only a fully failed sample can be trimmed")
    if trial["revision"] > trials.MAX_TRIMS:
        raise DomainError(409, "Trim attempt limit reached for this groove sample")
    if item.tile_code != trial["tile_code"]:
        raise DomainError(409, "Trim sample id must match the original mock tile")
    limit = tiles.channel(conn, trial["tile_code"], trial["channel"])["target_gap_mm"]
    record = conn.execute(
        "INSERT INTO trimming_notes(trial_id,original_revision,trim_tag,residual_limit) "
        "VALUES (%s,%s,%s,%s) RETURNING *",
        (key, trial["revision"], item.trim_tag, limit),
    ).fetchone()
    conn.execute(
        "UPDATE trim_trials SET revision=revision+1, state='recording' WHERE id=%s", (key,),
    )
    return record


def archive(conn, key, actor):
    """管理员独立归样：全过才放行，归样即封存逐对判定与所用曲线。"""
    trial = trials.find(conn, key, lock=True)
    if trial["state"] == "archived":
        raise DomainError(409, "Groove sample is already archived")
    if trial["owner"] == actor:
        raise DomainError(403, "Archiving requires an independent administrator")
    if trial["state"] != "checked":
        raise DomainError(409, "Only a fully passed sample can be archived")
    pairs = conn.execute(
        "SELECT * FROM trace_pairs WHERE trial_id=%s AND revision=%s AND state='passed' "
        "ORDER BY id",
        (key, trial["revision"]),
    ).fetchall()
    if not pairs:
        raise DomainError(409, "No scored pair is available for archiving")
    snapshot = conn.execute(
        "INSERT INTO archive_snapshots(trial_id,revision,pair_count,archived_by) "
        "VALUES (%s,%s,%s,%s) RETURNING *",
        (key, trial["revision"], len(pairs), actor),
    ).fetchone()
    for pair in pairs:
        near = conn.execute("SELECT points_mm FROM groove_traces WHERE id=%s", (pair["near_trace_id"],)).fetchone()
        far = conn.execute("SELECT points_mm FROM groove_traces WHERE id=%s", (pair["far_trace_id"],)).fetchone()
        conn.execute(
            "INSERT INTO archive_pair_snapshots(snapshot_id,pair_id,revision,near_trace_id,far_trace_id,"
            "near_points,far_points,shape,measured_gap,target_gap,gap_ok,embedding_x,embedding_y,decided_at) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (snapshot["id"], pair["id"], pair["revision"], pair["near_trace_id"], pair["far_trace_id"],
             near["points_mm"], far["points_mm"], pair["shape"], pair["measured_gap"], pair["target_gap"],
             pair["gap_ok"], pair["embedding_x"], pair["embedding_y"], pair["decided_at"]),
        )
    sealed = conn.execute(
        "UPDATE trim_trials SET state='archived', archived_by=%s WHERE id=%s RETURNING *",
        (actor, key),
    ).fetchone()
    return {"trial": sealed, "snapshot": snapshot, "pairs": len(pairs)}
