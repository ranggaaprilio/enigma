"""Epic 13: the composed preview descriptor -- one endpoint listing every service with its
role, port, health and both preview URL forms, so the frontend renders one coherent view instead
of stitching together `/services`, `/preview/sessions`, and guesswork.

Composes existing services rather than duplicating them: `WorkspaceServiceManager.list` (rows +
probe reconciliation), `to_response_list` (the per-service response dict) and
`PreviewAliasService` (stable URLs). The one additive change elsewhere is
`WorkspaceServiceManager.list(..., probe=False)`, used here because this endpoint is polled every
few seconds by the frontend and must cost zero sandbox round-trips.

Plan 10 A6 removed the advisory layer (dev-proxy wiring hints, recorded CORS findings, and the
other workspace advisories): the descriptor lists services, health and URLs only.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

from app.core.config import Settings
from app.models import Workspace
from app.services.preview_alias import PreviewAliasService, alias_prime_url, alias_url
from app.services.preview_capability import capability_from_host
from app.services.run_detection import framework_signature
from app.services.workspace_services import WorkspaceServiceManager

_WEB_SIGNATURES = frozenset({"vite", "next", "react-scripts", "nuxt", "remix", "ng serve"})
_API_SIGNATURES = frozenset(
    {
        "uvicorn",
        "fastapi",
        "manage.py runserver",
        "gunicorn",
        "flask",
        "artisan serve",
        "spring-boot",
        "bootrun",
        "rails",
    }
)
_WEB_PORTS = frozenset({5173, 3000, 4200, 4321, 1420})
_API_PORTS = frozenset({8000, 5000, 3001, 4000})

ServiceClass = Literal["web", "api", "other"]


def classify_service(*, command: str | None, port: int | None) -> ServiceClass:
    """web/api/other, from `run_detection.framework_signature` first (one source of truth for
    "what does this command run", shared with proxy-config attribution) and port only as a
    tiebreak. Port 8080 is deliberately ambiguous on its own -- both a plain web server and
    Spring Boot/Tomcat use it, and the latter already has its own signature."""
    if command:
        signature = framework_signature(command)
        if signature in _WEB_SIGNATURES:
            return "web"
        if signature in _API_SIGNATURES:
            return "api"
    if port in _WEB_PORTS:
        return "web"
    if port in _API_PORTS:
        return "api"
    return "other"


def entry_point_service(
    services: list[dict],
) -> tuple[UUID | None, Literal["explicit", "inferred"]]:
    """Falls back through, in order: an explicit `is_entry_point` row; the single `role='dev'`
    service; the single running service classified "web"; the only running service at all.
    Never requires a workspace to have one marked -- a workspace with nothing running yet
    simply has no entry point."""
    explicit = next((s for s in services if s.get("is_entry_point")), None)
    if explicit is not None:
        return explicit["id"], "explicit"

    dev_role = [s for s in services if s.get("role") == "dev"]
    if len(dev_role) == 1:
        return dev_role[0]["id"], "inferred"

    running = [s for s in services if s.get("status") == "running"]
    running_web = [
        s for s in running
        if classify_service(command=s.get("command"), port=s.get("port")) == "web"
    ]
    if len(running_web) == 1:
        return running_web[0]["id"], "inferred"
    if len(running) == 1:
        return running[0]["id"], "inferred"
    return None, "inferred"


@dataclass(frozen=True)
class ComposedService:
    service_id: UUID
    custom_command_id: UUID | None
    name: str
    role: str
    kind: str
    port: int | None
    status: str
    health_status: str
    health_checked_at: datetime | None
    is_entry_point: bool
    entry_point_source: Literal["explicit", "inferred"]
    branch: str | None
    worktree_id: UUID | None
    preview_session_id: UUID | None
    capability_url: str | None
    capability_url_rotates: bool
    alias: str | None
    alias_url: str | None
    alias_prime_url: str | None
    localhost_url: str | None


@dataclass(frozen=True)
class PreviewComposition:
    workspace_id: UUID
    preview_alias_enabled: bool
    proxy_base_url: str
    entry_point_service_id: UUID | None
    services: list[ComposedService]


class PreviewCompositionService:
    def __init__(
        self,
        session,
        settings: Settings,
        service_manager: WorkspaceServiceManager | None = None,
        alias_service: PreviewAliasService | None = None,
    ) -> None:
        self.session = session
        self.settings = settings
        self.service_manager = service_manager or WorkspaceServiceManager(session, settings)
        self.alias_service = alias_service or PreviewAliasService(session, settings)

    async def compose(self, workspace_id: UUID, user_id: UUID) -> PreviewComposition:
        rows, _primary = await self.service_manager.list(workspace_id, user_id, probe=False)
        workspace = await self.service_manager.get_workspace_for(workspace_id, user_id)

        if workspace.preview_alias_enabled:
            # Defensive: a service command created/enabled after aliases were turned on gets
            # its alias here rather than waiting for another `enable()` call.
            await self.alias_service.ensure_for_workspace(workspace)

        services_data = await self.service_manager.to_response_list(workspace, rows)
        entry_point_id, entry_point_source = entry_point_service(services_data)

        composed = [
            await self._compose_one(workspace, data, entry_point_id, entry_point_source)
            for data in services_data
        ]

        return PreviewComposition(
            workspace_id=workspace.id,
            preview_alias_enabled=bool(workspace.preview_alias_enabled),
            proxy_base_url=self.settings.preview_proxy_base_url,
            entry_point_service_id=entry_point_id,
            services=composed,
        )

    async def _compose_one(
        self,
        workspace: Workspace,
        data: dict,
        entry_point_id: UUID | None,
        entry_point_source: Literal["explicit", "inferred"],
    ) -> ComposedService:
        capability_value: str | None = None
        if data.get("public_url"):
            try:
                netloc = data["public_url"].split("//", 1)[-1].split("/", 1)[0]
                capability_value = capability_from_host(
                    netloc, base_url=self.settings.preview_proxy_base_url
                )
            except Exception:  # noqa: BLE001 - a malformed public_url just means no prime url
                capability_value = None

        alias_row = None
        alias_url_value: str | None = None
        alias_prime_url_value: str | None = None
        if workspace.preview_alias_enabled:
            alias_row = await self.alias_service.alias_for_row(
                workspace.id, data.get("custom_command_id")
            )
            if alias_row is not None and alias_row.enabled:
                alias_url_value = alias_url(
                    alias_row.alias, base_url=self.settings.preview_proxy_base_url
                )
                if capability_value:
                    alias_prime_url_value = alias_prime_url(
                        alias_row.alias,
                        base_url=self.settings.preview_proxy_base_url,
                        capability=capability_value,
                        capability_query_param=self.settings.preview_alias_capability_query_param,
                    )

        localhost_url = f"http://127.0.0.1:{data['port']}" if data.get("port") else None

        return ComposedService(
            service_id=data["id"],
            custom_command_id=data.get("custom_command_id"),
            name=data["name"],
            role=data["role"],
            kind=data["kind"],
            port=data.get("port"),
            status=data["status"],
            health_status=data.get("health_status", "unknown"),
            health_checked_at=data.get("health_checked_at"),
            is_entry_point=data["id"] == entry_point_id,
            entry_point_source=entry_point_source,
            branch=data.get("branch"),
            worktree_id=data.get("worktree_id"),
            preview_session_id=data.get("preview_session_id"),
            capability_url=data.get("public_url"),
            capability_url_rotates=True,
            alias=alias_row.alias if alias_row is not None else None,
            alias_url=alias_url_value,
            alias_prime_url=alias_prime_url_value,
            localhost_url=localhost_url,
        )
