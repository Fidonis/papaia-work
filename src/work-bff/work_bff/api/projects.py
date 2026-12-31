"""The person's projects: chats of one topic with instructions and files that apply to every one
of them (`work_bff.projects`). Nobody else sees a project: every query names its owner, and
another person's project is not found.

A project holds instructions and files; chats are started in it or moved into it, one project per
chat. Deleting a project removes its files and keeps its chats.
"""

from __future__ import annotations

from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, status
from fastapi.responses import StreamingResponse
from papaia_kit.authz import Effect
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import undefer

from work_bff import projects
from work_bff.api import files as files_api
from work_bff.api.schemas import (
    FileOut,
    ProjectChat,
    ProjectList,
    ProjectSummary,
    ProjectWrite,
)
from work_bff.api.schemas import (
    Project as ProjectOut,
)
from work_bff.audit import operation_event
from work_bff.auth.deps import CurrentPrincipal
from work_bff.auth.sessions import Principal
from work_bff.db import (
    Conversation,
    ConversationProject,
    Project,
    ProjectFile,
    as_utc,
    listed_filter,
    utcnow,
)
from work_bff.erasure import journaled
from work_bff.erasure.applied import store_applied
from work_bff.erasure.person import object_ref
from work_bff.files import store
from work_bff.files.extract import Content, FileRefused
from work_bff.guard import Acting, require_effect
from work_bff.state import AppState, get_state

router = APIRouter(prefix="/api/v1/projects", tags=["projects"])
State = Annotated[AppState, Depends(get_state)]


def _not_found() -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")


async def _own(db: AsyncSession, project_id: str, sub: str, *, lock: bool = False) -> Project:
    statement = select(Project).where(Project.id == project_id, Project.owner == sub)
    if lock:
        statement = statement.with_for_update()
    project = await db.scalar(statement)
    if project is None:
        raise _not_found()
    return project


async def _record(
    state: AppState,
    db: AsyncSession,
    acting: Acting,
    object_type: str,
    object_id: str,
) -> None:
    await state.audit.record(
        db,
        operation_event(
            acting.principal, acting.request, object_ref={"type": object_type, "id": object_id}
        ),
    )


def _file(row: ProjectFile) -> FileOut:
    return FileOut(
        id=row.id,
        name=row.name,
        media_type=row.media_type,
        size=row.size,
        pages=row.pages,
        chars=row.text_chars,
        truncated=row.truncated,
        search=None,
    )


async def _out(state: AppState, principal: Principal, project_id: str) -> ProjectOut:
    async with state.db.sessionmaker() as db:
        project = await _own(db, project_id, principal.sub)
        rows = await db.scalars(
            select(ProjectFile)
            .where(ProjectFile.project_id == project.id)
            .order_by(ProjectFile.created_at, ProjectFile.id)
        )
        chats = await db.scalars(
            select(Conversation)
            .join(ConversationProject, ConversationProject.conversation_id == Conversation.id)
            .where(ConversationProject.project_id == project.id, *listed_filter(principal.sub))
            .order_by(Conversation.updated_at.desc(), Conversation.id.desc())
        )
        return ProjectOut(
            id=project.id,
            name=project.name,
            instructions=project.instructions,
            created_at=as_utc(project.created_at),
            updated_at=as_utc(project.updated_at),
            files=[_file(row) for row in rows],
            chats=[
                ProjectChat(id=c.id, title=c.title, updated_at=as_utc(c.updated_at)) for c in chats
            ],
            files_limit=projects.FILES_MAX,
        )


@router.get("", response_model=ProjectList)
async def list_projects(principal: CurrentPrincipal, state: State) -> ProjectList:
    async with state.db.sessionmaker() as db:
        rows = list(await db.scalars(select(Project).where(Project.owner == principal.sub)))
        files = dict(
            (
                await db.execute(
                    select(ProjectFile.project_id, func.count())
                    .where(ProjectFile.project_id.in_([p.id for p in rows]))
                    .group_by(ProjectFile.project_id)
                )
            ).all()
        )
        chats = dict(
            (
                await db.execute(
                    select(ConversationProject.project_id, func.count())
                    .join(Conversation, Conversation.id == ConversationProject.conversation_id)
                    .where(
                        ConversationProject.project_id.in_([p.id for p in rows]),
                        *listed_filter(principal.sub),
                    )
                    .group_by(ConversationProject.project_id)
                )
            ).all()
        )
    rows.sort(key=lambda p: (p.name.casefold(), p.id))
    return ProjectList(
        items=[
            ProjectSummary(
                id=p.id,
                name=p.name,
                chats=chats.get(p.id, 0),
                files=files.get(p.id, 0),
                updated_at=as_utc(p.updated_at),
            )
            for p in rows
        ],
        limit=projects.PROJECTS_MAX,
    )


@router.post("", response_model=ProjectOut, status_code=status.HTTP_201_CREATED)
async def create(body: ProjectWrite, principal: CurrentPrincipal, state: State) -> ProjectOut:
    acting = await require_effect(state, principal, "create_project", Effect.WRITE)
    project = Project(owner=principal.sub, name=body.name, instructions=body.instructions.strip())
    # Counted and added in one go, so that two requests do not both take the last place.
    async with state.projects_lock, state.db.sessionmaker() as db, db.begin():
        held = await db.scalar(
            select(func.count()).select_from(Project).where(Project.owner == principal.sub)
        )
        if int(held or 0) >= projects.PROJECTS_MAX:
            raise HTTPException(status.HTTP_409_CONFLICT, detail="project_limit")
        db.add(project)
        await db.flush()
        await _record(state, db, acting, "project", project.id)
    return await _out(state, principal, project.id)


@router.get("/{project_id}", response_model=ProjectOut)
async def get_project(project_id: str, principal: CurrentPrincipal, state: State) -> ProjectOut:
    return await _out(state, principal, project_id)


@router.put("/{project_id}", response_model=ProjectOut)
async def change(
    project_id: str, body: ProjectWrite, principal: CurrentPrincipal, state: State
) -> ProjectOut:
    """New name and instructions; the next step of every chat of the project takes them."""
    acting = await require_effect(state, principal, "change_project", Effect.WRITE)
    async with state.db.sessionmaker() as db, db.begin():
        project = await _own(db, project_id, principal.sub, lock=True)
        project.name = body.name
        project.instructions = body.instructions.strip()
        project.updated_at = utcnow()
        await projects.drop_held(db, projects.chats_of(project.id))
        await _record(state, db, acting, "project", project.id)
    return await _out(state, principal, project_id)


@router.delete("/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove(project_id: str, principal: CurrentPrincipal, state: State) -> Response:
    """Deleted for good with its files. Its chats stay and go on without its instructions."""
    acting = await require_effect(state, principal, "delete_project", Effect.DELETE)
    async with state.db.sessionmaker() as db:
        await _own(db, project_id, principal.sub)
    journal_seq = await journaled(
        state.erasure,
        object_ref("project", project_id),
        principal.sub,
        correlation_id=acting.request.correlation_id,
    )
    async with state.db.sessionmaker() as db, db.begin():
        removed = await projects.delete_project(db, project_id, principal.sub)
        await store_applied(db, journal_seq)
        if removed:
            await _record(state, db, acting, "project", project_id)
    if not removed:
        raise _not_found()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{project_id}/files", response_class=StreamingResponse)
async def upload(
    project_id: str,
    request: Request,
    principal: CurrentPrincipal,
    state: State,
    x_file_name: Annotated[str, Header(min_length=1, max_length=4096)],
) -> StreamingResponse:
    """A file for the project, read like one of a conversation: the same stream."""
    acting = await require_effect(state, principal, "add_project_file", Effect.WRITE)
    async with state.db.sessionmaker() as db:
        await _own(db, project_id, principal.sub)
        held = await db.scalar(
            select(func.count())
            .select_from(ProjectFile)
            .where(ProjectFile.project_id == project_id)
        )
    if int(held or 0) >= projects.FILES_MAX:
        # Read and thrown away, so the answer arrives instead of a broken connection.
        async for _ in request.stream():
            pass
        raise FileRefused("project_full")

    async def add(name: str, data: bytes, content: Content) -> FileOut:
        row = await store.add_to_project(
            state.db.sessionmaker,
            state.files_lock,
            owner=principal.sub,
            project_id=project_id,
            name=name,
            data=data,
            content=content,
            quota=state.settings.files_person_max_bytes,
        )
        await state.audit.record_alone(
            operation_event(
                acting.principal,
                acting.request,
                object_ref={"type": "project_file", "id": row.id},
            ),
            state.db.sessionmaker,
        )
        return _file(row)

    return await files_api.receive(request, state, principal, x_file_name, add)


@router.delete("/{project_id}/files/{file_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_file(
    project_id: str, file_id: str, principal: CurrentPrincipal, state: State
) -> Response:
    acting = await require_effect(state, principal, "delete_project_file", Effect.DELETE)
    async with state.db.sessionmaker() as db:
        await _own(db, project_id, principal.sub)
        found = await db.scalar(
            select(ProjectFile.id).where(
                ProjectFile.id == file_id, ProjectFile.project_id == project_id
            )
        )
    if found is None:
        raise _not_found()
    journal_seq = await journaled(
        state.erasure,
        object_ref("project_file", file_id),
        principal.sub,
        correlation_id=acting.request.correlation_id,
    )
    async with state.db.sessionmaker() as db, db.begin():
        removed = await projects.delete_file(db, file_id, principal.sub)
        await store_applied(db, journal_seq)
        if removed:
            await _record(state, db, acting, "project_file", file_id)
    if not removed:
        raise _not_found()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{project_id}/files/{file_id}")
async def download(
    project_id: str, file_id: str, principal: CurrentPrincipal, state: State
) -> Response:
    """The file as the person brought it, always as a download: it is foreign content."""
    async with state.db.sessionmaker() as db:
        row = await db.scalar(
            select(ProjectFile)
            .join(Project, Project.id == ProjectFile.project_id)
            .where(
                ProjectFile.id == file_id,
                Project.id == project_id,
                Project.owner == principal.sub,
            )
            .options(undefer(ProjectFile.data))
        )
    if row is None:
        raise _not_found()
    # The name in UTF-8 (RFC 6266), a fixed ASCII name before it.
    disposition = f"attachment; filename=\"file\"; filename*=UTF-8''{quote(row.name, safe='')}"
    return Response(
        row.data,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": disposition,
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox",
        },
    )


@router.put("/{project_id}/chats/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def add_chat(
    project_id: str, conversation_id: str, principal: CurrentPrincipal, state: State
) -> Response:
    """Moves a chat of the person into the project, out of another one it was in."""
    acting = await require_effect(state, principal, "add_project_chat", Effect.WRITE)
    async with state.db.sessionmaker() as db, db.begin():
        await _own(db, project_id, principal.sub, lock=True)
        found = await db.scalar(
            select(Conversation.id)
            .where(Conversation.id == conversation_id, *listed_filter(principal.sub))
            .with_for_update()
        )
        if found is None:
            raise _not_found()
        await projects.drop_held(db, [conversation_id])
        await db.execute(
            delete(ConversationProject).where(
                ConversationProject.conversation_id == conversation_id
            )
        )
        db.add(ConversationProject(conversation_id=conversation_id, project_id=project_id))
        await db.flush()
        await _record(state, db, acting, "conversation", conversation_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/{project_id}/chats/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_chat(
    project_id: str, conversation_id: str, principal: CurrentPrincipal, state: State
) -> Response:
    """Takes a chat out of the project; the chat stays."""
    acting = await require_effect(state, principal, "remove_project_chat", Effect.WRITE)
    async with state.db.sessionmaker() as db, db.begin():
        await _own(db, project_id, principal.sub, lock=True)
        there = await db.scalar(
            select(ConversationProject.conversation_id).where(
                ConversationProject.conversation_id == conversation_id,
                ConversationProject.project_id == project_id,
            )
        )
        if there is None:
            raise _not_found()
        await projects.drop_held(db, [conversation_id])
        await db.execute(
            delete(ConversationProject).where(
                ConversationProject.conversation_id == conversation_id
            )
        )
        await _record(state, db, acting, "conversation", conversation_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
