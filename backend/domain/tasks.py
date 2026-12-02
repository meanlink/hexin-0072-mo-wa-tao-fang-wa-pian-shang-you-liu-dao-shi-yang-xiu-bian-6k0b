from core.errors import DomainError
from domain.inference import assess


def run(conn, kind, payload, job_id=None):
    if kind != "assess-glaze-flow":
        raise DomainError(400, "Unsupported ceramic sample job")
    return assess(conn, payload["trial_id"], payload.get("revision"), job_id)
