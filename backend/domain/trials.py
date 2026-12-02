from core.errors import DomainError
from core.jobs import enqueue
from domain.tiles import channel

# 可继续描线/撤线的状态：queued 也允许撤线，此时在途作业凭配对版本自然失效
EDITABLE_STATES = ("recording", "queued", "retrace", "checked")
MAX_REVISION = 6
MAX_TRIMS = MAX_REVISION - 1


def find(conn, key, *, lock=False):
    query = "SELECT * FROM trim_trials WHERE id=%s" + (" FOR UPDATE" if lock else "")
    row = conn.execute(query, (key,)).fetchone()
    if row is None:
        raise DomainError(404, "Tile trim trial not found")
    return row


def require_owner(conn, key, actor):
    """锁定试样行并校验归属；所有写操作共用，保证补描/撤线/归样按入账先后串行。"""
    row = find(conn, key, lock=True)
    if row["owner"] != actor:
        raise DomainError(403, "Only the trial owner can change this groove sample")
    if row["state"] == "archived":
        raise DomainError(409, "Archived groove samples are sealed and cannot change")
    return row


def create(conn, code, number, actor):
    channel(conn, code, number)
    return conn.execute(
        "INSERT INTO trim_trials(tile_code,channel,owner) VALUES (%s,%s,%s) RETURNING *",
        (code, number, actor),
    ).fetchone()


def active_traces(conn, key, revision):
    return conn.execute(
        "SELECT * FROM groove_traces WHERE trial_id=%s AND revision=%s AND state='active' "
        "ORDER BY endpoint",
        (key, revision),
    ).fetchall()


def active_pair(conn, key, revision):
    return conn.execute(
        "SELECT * FROM trace_pairs WHERE trial_id=%s AND revision=%s AND state<>'superseded'",
        (key, revision),
    ).fetchone()


def refresh_state(conn, key, revision):
    """按当前修订的有效配对重新汇总试样状态：全过待归样、全不过待修边、有过有不过复描。"""
    pairs = conn.execute(
        "SELECT state FROM trace_pairs WHERE trial_id=%s AND revision=%s AND state<>'superseded'",
        (key, revision),
    ).fetchall()
    if not pairs:
        state = "recording"
    elif any(p["state"] == "pending" for p in pairs):
        state = "queued"
    else:
        verdicts = {p["state"] for p in pairs}
        if verdicts == {"passed"}:
            state = "checked"
        elif verdicts == {"failed"}:
            state = "needs_trim"
        else:
            state = "retrace"
    conn.execute("UPDATE trim_trials SET state=%s WHERE id=%s", (state, key))
    return state


def queue(conn, key, actor):
    """两端齐了才交叉配对，并把这一对待判分配给同批标样作业。"""
    row = require_owner(conn, key, actor)
    if active_pair(conn, key, row["revision"]) is not None:
        raise DomainError(409, "This revision already has an open or scored pair")
    traces = active_traces(conn, key, row["revision"])
    if {t["endpoint"] for t in traces} != {"near", "far"}:
        raise DomainError(409, "Both near and far ends must be traced before pairing")
    near = next(t for t in traces if t["endpoint"] == "near")
    far = next(t for t in traces if t["endpoint"] == "far")
    job = enqueue(conn, "assess-glaze-flow", {"trial_id": key, "revision": row["revision"]})
    pair = conn.execute(
        "INSERT INTO trace_pairs(trial_id,revision,near_trace_id,far_trace_id,job_id) "
        "VALUES (%s,%s,%s,%s,%s) RETURNING *",
        (key, row["revision"], near["id"], far["id"], job["id"]),
    ).fetchone()
    conn.execute("UPDATE trim_trials SET state='queued' WHERE id=%s", (key,))
    return {"job": job, "pair": pair}
