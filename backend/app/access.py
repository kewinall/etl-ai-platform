"""P1-02 business APIs fail closed until the P1-04 session adapter exists."""
from dataclasses import dataclass
from uuid import UUID

from app.contracts import DomainError


@dataclass(frozen=True)
class Actor:
    id: UUID


def current_actor() -> Actor:
    raise DomainError(401, "LOGIN_REQUIRED", "請先登入。")


def authorize(conn, actor: Actor, project_id: UUID, write=False):
    row = conn.execute("""SELECT m.roles FROM memberships m JOIN users u ON u.id=m.user_id
        WHERE m.project_id=%s AND m.user_id=%s AND u.active FOR SHARE OF m,u""",
        (project_id, actor.id)).fetchone()
    if not row or (write and not set(row["roles"]) & {"editor", "project_admin"}):
        raise DomainError(403, "PROJECT_ACCESS_DENIED", "沒有此專案的操作權限。")
