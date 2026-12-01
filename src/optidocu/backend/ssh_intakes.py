"""Resolve original RFQ access for browser sessions backed by a personal SSH login."""

from sqlalchemy import and_, or_, select, tuple_

from optidocu.a_pipeline.state import WorkflowStore, directory
from optidocu.backend.db import RfqIntake
from optidocu.backend.service import Backend, ServiceError

Scope = tuple[str, str]


def _owner_scopes(actor: str) -> set[Scope]:
    return {(scope["company"], scope["division"]) for scope in directory()["scopes"]
            if actor in scope["owners"]}


def _denied() -> ServiceError:
    return ServiceError("scope_denied", "이 RFQ 접수에 대한 주관 권한이 없습니다.", 403)


def owner_scope(actor: str, company: str | None = None, division: str | None = None) -> Scope:
    scopes = _owner_scopes(actor)
    if not scopes:
        raise _denied()
    if company is None and division is None and len(scopes) == 1:
        return next(iter(scopes))
    if not company or not division:
        raise ServiceError("intake_scope_required", "접수할 회사와 사업부를 선택하세요.", 422)
    if (company, division) not in scopes:
        raise _denied()
    return company, division


def _stored_scope(service: Backend, intake_id: str) -> Scope | None:
    with service.sessions() as session:
        row = session.execute(select(RfqIntake.company, RfqIntake.division)
                              .where(RfqIntake.id == intake_id)).one_or_none()
    if row is None:
        raise ServiceError("intake_not_found", "RFQ 접수를 찾을 수 없습니다.", 404)
    if row.company is None and row.division is None:
        return None
    if row.company is None or row.division is None:
        raise _denied()
    return row.company, row.division


def _legacy_scope(service: Backend, intake_id: str) -> Scope | None:
    workflow = WorkflowStore(service.settings.storage_root).read(intake_id)
    return (workflow["company"], workflow["division"]) if workflow else None


def visible_intakes(service: Backend, actor: str, limit: int = 50) -> list[dict]:
    scopes = _owner_scopes(actor)
    if not scopes:
        return []
    unassigned = and_(RfqIntake.company.is_(None), RfqIntake.division.is_(None))
    query = (select(RfqIntake)
             .where(or_(tuple_(RfqIntake.company, RfqIntake.division).in_(scopes), unassigned))
             .order_by(RfqIntake.created_at.desc(), RfqIntake.id))
    legacy_scopes = None
    result = []
    with service.sessions() as session:
        for intake in session.scalars(query).yield_per(100):
            if intake.company is None:
                if legacy_scopes is None:
                    legacy_scopes = WorkflowStore(service.settings.storage_root).intake_scopes()
                if legacy_scopes.get(intake.id) not in scopes:
                    continue
            result.append(service._intake_view(session, intake))
            if len(result) == limit:
                break
    return result


def require_source(service: Backend, actor: str, intake_id: str) -> None:
    scopes = _owner_scopes(actor)
    if not scopes:
        raise _denied()
    scope = _stored_scope(service, intake_id) or _legacy_scope(service, intake_id)
    if scope not in scopes:
        raise _denied()


def check_start(service: Backend, intake_id: str, company: str, division: str, *, ssh_actor: str | None = None) -> None:
    """Prevent any credential from starting a scoped upload in another tenant.

    The existing start route authorizes the requested owner. A legacy intake without
    an existing assignment still requires the original service credential to start.
    """
    scope = _stored_scope(service, intake_id)
    if ssh_actor is not None:
        owner_scope(ssh_actor, company, division)
        scope = scope or _legacy_scope(service, intake_id)
        if scope is None:
            raise _denied()
    if scope is not None and scope != (company, division):
        raise _denied()
