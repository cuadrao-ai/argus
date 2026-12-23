from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from psycopg import Error as PostgresError
from psycopg_pool import PoolTimeout
from pydantic import BeforeValidator
from starlette.exceptions import HTTPException

from argus.api.business import BusinessPerson, require_business_person
from argus.api.business_drafts import DraftContext, action_problem, require_drafts
from argus.api.business_naming import require_business_name
from argus.api.dependencies import problem
from argus.api.documents import NO_STORE, require_saved_documents
from argus.api.rate_limits import InFlightGate
from argus.domain.business.authority import ActionError
from argus.domain.business.export import ExportLimit, ExportPeriod, export_package
from argus.domain.business.reporting_file import (
    content_disposition,
    file_locale,
    package_filename,
)
from argus.domain.calendar_date import calendar_date
from argus.domain.ingestion.documents.service import DocumentsService


class ExportRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def no_store(request: Request):
            try:
                response = await handler(request)
            except RequestValidationError as error:
                validation = request.app.exception_handlers.get(
                    RequestValidationError, request_validation_exception_handler
                )
                response = await validation(request, error)
            except HTTPException as error:
                error.headers = {**(error.headers or {}), **NO_STORE}
                raise
            response.headers.update(NO_STORE)
            return response

        return no_store


router = APIRouter(
    prefix="/business/exports",
    tags=["business"],
    route_class=ExportRoute,
    responses={
        403: {
            "description": "`business_grant_not_live`: the chosen grant (`X-Business-Grant`) is missing, someone else's, revoked or expired; `business_permission_denied`: the live grant does not allow this."
        }
    },
)


_packages = InFlightGate()


@contextmanager
def _export_slot(request: Request, person_id: str) -> Iterator[None]:
    key = f"person:{person_id}"

    def busy() -> HTTPException:
        return problem(
            request, status_code=429, code="too_many_requests",
            title="Too Many Requests", detail="too_many_requests",
            headers={**NO_STORE, "Retry-After": "5"},
        )

    if not _packages.take(key, limit=1):
        raise busy()
    try:
        if not _packages.take("process", limit=2):
            raise busy()
        try:
            yield
        finally:
            _packages.release("process")
    finally:
        _packages.release(key)


CalendarDate = Annotated[date, BeforeValidator(calendar_date)]
Language = Annotated[
    str | None,
    Header(
        alias="Accept-Language",
        description="Language for the file name. Send en or es-419 (default).",
    ),
]


@router.get(
    "",
    response_class=Response,
    responses={
        200: {
            "description": "The close-Business handover package: the original receipts under `originals/`, `records.csv`, `records.xlsx`, `personal.csv`, `unresolved.csv` and `manifest.json`. It carries no DGII file.",
            "content": {
                "application/zip": {"schema": {"type": "string", "format": "binary"}}
            },
            "headers": {
                "Content-Disposition": {
                    "description": "Attachment with an ASCII filename fallback and a UTF-8 filename*.",
                    "schema": {"type": "string"},
                }
            },
        },
        403: {"description": "The live grant does not permit reading this Business."},
        404: {"description": "The Business or canonical draft anchor is unavailable."},
        409: {"description": "Records changed again while the export refreshed its snapshot."},
        413: {
            "description": "A bounded export collection, cell or archive limit was exceeded."
        },
        429: {
            "description": "Another export is in flight for this person or the process is busy.",
            "headers": {"Retry-After": {"schema": {"type": "string"}}},
        },
    },
)
def download_export(
    request: Request,
    start: Annotated[CalendarDate, Query()],
    end: Annotated[CalendarDate, Query()],
    context: Annotated[DraftContext, Depends(require_drafts)],
    person: Annotated[BusinessPerson, Depends(require_business_person)],
    documents: Annotated[DocumentsService, Depends(require_saved_documents)],
    draft_id: Annotated[UUID | None, Query()] = None,
    language: Language = None,
):
    if any(
        key not in {"start", "end", "draft_id"}
        or len(request.query_params.getlist(key)) != 1
        for key in request.query_params
    ):
        raise problem(
            request,
            status_code=422,
            code="validation_error",
            title="Validation Error",
            detail="Only start, end and an optional draft_id are accepted.",
            headers=NO_STORE,
        )
    try:
        period = ExportPeriod(start, end)
    except ValueError as error:
        raise problem(
            request,
            status_code=422,
            code=str(error),
            title="Invalid export period",
            detail=str(error),
            headers=NO_STORE,
        ) from None
    try:
        with _export_slot(request, person.person_id):
            # The Business the caller is working in: a chosen client's, else their own.
            actor = (
                context.for_draft(draft_id)
                if draft_id is not None
                else context.for_space(request, person.spaces)
            )
            if "assign_owner" in actor.permissions:
                require_business_name(request, person.spaces, str(actor.actor.space_id))
            objects = getattr(documents.store, "objects", None)
            if objects is None:
                raise problem(
                    request,
                    status_code=503,
                    code="business_export_unavailable",
                    title="Export unavailable",
                    detail="Original source storage is unavailable.",
                    headers=NO_STORE,
                )
            package = export_package(context.service.authority, actor, period, objects)
    except ActionError as error:
        raise action_problem(request, error.result) from None
    except ExportLimit as error:
        raise problem(
            request,
            status_code=413,
            code=str(error),
            title="Export limit exceeded",
            detail=str(error),
            headers=NO_STORE,
        ) from None
    except (PostgresError, PoolTimeout):
        raise problem(
            request,
            status_code=503,
            code="business_export_unavailable",
            title="Export unavailable",
            detail="The authorized export snapshot is unavailable.",
            headers=NO_STORE,
        ) from None
    filename = package_filename(
        business_name=package.business_name,
        business_rnc=package.business_rnc,
        start=start,
        end=end,
        observed_at=package.captured_at,
        locale=file_locale(language),
    )
    return Response(
        package.content,
        media_type="application/zip",
        headers={
            **NO_STORE,
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": content_disposition(filename),
        },
    )
