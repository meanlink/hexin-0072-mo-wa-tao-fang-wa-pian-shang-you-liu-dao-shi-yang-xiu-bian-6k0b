from core.errors import DomainError
from domain import trials


def _open_revision(row):
    if row["state"] == "needs_trim":
        raise DomainError(409, "A fully failed sample must be trimmed before tracing again")
    if row["state"] not in trials.EDITABLE_STATES:
        raise DomainError(
            409,
            "Curves can only change while recording, queued, in retrace or awaiting archive",
        )
    return row["revision"]


def record(conn, key, item, actor):
    """同槽反复描线：同端新线入账时，旧线作废保留；若已有配对，配对及判分一并失效。"""
    row = trials.require_owner(conn, key, actor)
    revision = _open_revision(row)
    conn.execute(
        "UPDATE groove_traces SET state='superseded', superseded_at=now() "
        "WHERE trial_id=%s AND revision=%s AND endpoint=%s AND state='active'",
        (key, revision, item.endpoint),
    )
    conn.execute(
        "UPDATE trace_pairs SET state='superseded' "
        "WHERE trial_id=%s AND revision=%s AND state<>'superseded'",
        (key, revision),
    )
    trace = conn.execute(
        "INSERT INTO groove_traces(trial_id,revision,endpoint,points_mm,recorded_by) "
        "VALUES (%s,%s,%s,%s,%s) RETURNING *",
        (key, revision, item.endpoint, item.points_mm, actor),
    ).fetchone()
    state = trials.refresh_state(conn, key, revision)
    return {"trace": trace, "trial_state": state}


def withdraw(conn, key, endpoint, actor):
    """老师撤错描：只作废这一端的当前曲线，另一端照旧；复描不占修边次数。"""
    row = trials.require_owner(conn, key, actor)
    revision = _open_revision(row)
    current = conn.execute(
        "SELECT * FROM groove_traces WHERE trial_id=%s AND revision=%s AND endpoint=%s AND state='active'",
        (key, revision, endpoint),
    ).fetchone()
    if current is None:
        raise DomainError(404, "No active curve at this end to withdraw")
    conn.execute(
        "UPDATE groove_traces SET state='superseded', superseded_at=now() WHERE id=%s",
        (current["id"],),
    )
    conn.execute(
        "UPDATE trace_pairs SET state='superseded' "
        "WHERE trial_id=%s AND revision=%s AND state<>'superseded'",
        (key, revision),
    )
    state = trials.refresh_state(conn, key, revision)
    return {"withdrawn_trace_id": current["id"], "trial_state": state}
