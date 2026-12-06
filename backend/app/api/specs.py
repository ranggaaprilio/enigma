from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import CURRENT_USER_DEP
from app.api.rate_limits import SANDBOX_RATE_LIMIT_DEP, SPEC_RUN_RATE_LIMIT_DEP
from app.api.workspaces import repository_error
from app.core.config import Settings, get_settings
from app.db.session import async_session_maker, get_db_session
from app.models import User
from app.schemas.specs import (
    AnalyzeAnswersRequest,
    OpenQuestion,
    OpenQuestionsResponse,
    RequestChangesRequest,
    SpecArtifactItem,
    SpecArtifactListResponse,
    SpecArtifactResponse,
    SpecPhaseName,
    SpecPhaseResponse,
    SpecPullRequestSummary,
    SpecQaApproveRequest,
    SpecWorkflowCreateRequest,
    SpecWorkflowResponse,
)
from app.schemas.verification import VerificationRunResponse
from app.services.access import WorkspaceAccessDeniedError
from app.services.agents import AgentConfigurationError, AgentRunAlreadyActiveError
from app.services.budgets import BudgetExceededError
from app.services.github_client import GitHubApiError
from app.services.repositories import (
    GitCommandError,
    PullRequestsUnsupportedError,
    RepositoryCredentialNotFoundError,
    RepositoryNotClonedError,
    RepositoryTokenError,
)
from app.services.sandbox import SandboxRuntimeError
from app.services.spec_qa import (
    InvalidQaProbesError,
    SpecQaImplementedError,
    SpecQaNotProposedError,
    SpecQaRunActiveError,
    SpecQaRunningError,
    SpecQaStaleError,
)
from app.services.speckit import (
    InvalidArtifactPathError,
    InvalidSpecPhaseError,
    SpecFeatureSlugConflictError,
    SpecGateError,
    SpecKitNotReadyError,
    SpecKitService,
    SpecPhaseNotFoundError,
    SpecPhaseNotReviewableError,
    SpecPhaseNotRunningError,
    SpecPhaseRequiresVerificationError,
    SpecVerificationNotConfiguredError,
    SpecWorkflowNotFoundError,
    SpecWorkflowNotReadyForPullRequestError,
)
from app.services.verification.orchestrator import VerificationRunAlreadyActiveError
from app.services.workspaces import WorkspaceNotFoundError

router = APIRouter(prefix="/workspaces/{workspace_id}/spec", tags=["spec"])

DB_SESSION_DEP = Depends(get_db_session)
SETTINGS_DEP = Depends(get_settings)


async def get_speckit_service(
    session: AsyncSession = DB_SESSION_DEP,
    settings: Settings = SETTINGS_DEP,
) -> SpecKitService:
    return SpecKitService(
        session=session,
        session_maker=async_session_maker,
        settings=settings,
    )


SPECKIT_SERVICE_DEP = Depends(get_speckit_service)


# Git/GitHub failures while handing a workflow over as a PR; mapped (and redacted) exactly as
# the repository routes map them.
_PULL_REQUEST_ERRORS = (
    GitCommandError,
    GitHubApiError,
    PullRequestsUnsupportedError,
    RepositoryCredentialNotFoundError,
    RepositoryNotClonedError,
    RepositoryTokenError,
    SandboxRuntimeError,
)


def _map_spec_error(error: Exception) -> HTTPException:
    if isinstance(error, WorkspaceNotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found")
    if isinstance(error, WorkspaceAccessDeniedError):
        return HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to drive this workspace",
        )
    if isinstance(error, SpecWorkflowNotFoundError):
        return HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Spec workflow not found"
        )
    if isinstance(error, (SpecPhaseNotFoundError, InvalidSpecPhaseError)):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Spec phase not found")
    if isinstance(error, InvalidArtifactPathError):
        return HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid artifact path"
        )
    if isinstance(error, SpecFeatureSlugConflictError):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error))
    if isinstance(error, (SpecGateError, SpecPhaseNotRunningError)):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error))
    if isinstance(
        error,
        (
            SpecQaNotProposedError,
            SpecQaRunningError,
            SpecQaRunActiveError,
            SpecQaStaleError,
            SpecQaImplementedError,
        ),
    ):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error))
    if isinstance(error, InvalidQaProbesError):
        return HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error)
        )
    if isinstance(error, SpecPhaseNotReviewableError):
        return HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Phase is not awaiting review",
        )
    if isinstance(error, (SpecPhaseRequiresVerificationError, SpecVerificationNotConfiguredError)):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error))
    if isinstance(error, VerificationRunAlreadyActiveError):
        return HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Workspace already has an active verification run",
        )
    if isinstance(error, AgentRunAlreadyActiveError):
        return HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Workspace already has an active agent run",
        )
    if isinstance(error, BudgetExceededError):
        return HTTPException(status_code=status.HTTP_402_PAYMENT_REQUIRED, detail=str(error))
    if isinstance(error, SpecWorkflowNotReadyForPullRequestError):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error))
    if isinstance(error, _PULL_REQUEST_ERRORS):
        return repository_error(error)
    if isinstance(error, SpecKitNotReadyError):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error))
    if isinstance(error, AgentConfigurationError):
        return HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(error),
        )
    raise error


@router.post(
    "/workflows",
    dependencies=[SPEC_RUN_RATE_LIMIT_DEP],
    response_model=SpecWorkflowResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_spec_workflow(
    workspace_id: UUID,
    payload: SpecWorkflowCreateRequest,
    current_user: User = CURRENT_USER_DEP,
    service: SpecKitService = SPECKIT_SERVICE_DEP,
) -> SpecWorkflowResponse:
    try:
        workflow = await service.start_workflow(
            workspace_id,
            current_user.id,
            payload.feature_name,
            payload.description,
            verification=payload.verification.model_dump() if payload.verification else None,
        )
    except Exception as error:  # noqa: BLE001 - re-raised by _map_spec_error
        raise _map_spec_error(error) from None
    return SpecWorkflowResponse.model_validate(workflow)


@router.get("/workflows", response_model=list[SpecWorkflowResponse])
async def list_spec_workflows(
    workspace_id: UUID,
    current_user: User = CURRENT_USER_DEP,
    service: SpecKitService = SPECKIT_SERVICE_DEP,
) -> list[SpecWorkflowResponse]:
    try:
        workflows = await service.list_workflows(workspace_id, current_user.id)
    except Exception as error:  # noqa: BLE001
        raise _map_spec_error(error) from None
    return [SpecWorkflowResponse.model_validate(workflow) for workflow in workflows]


@router.get("/workflows/{workflow_id}", response_model=SpecWorkflowResponse)
async def get_spec_workflow(
    workspace_id: UUID,
    workflow_id: UUID,
    current_user: User = CURRENT_USER_DEP,
    service: SpecKitService = SPECKIT_SERVICE_DEP,
) -> SpecWorkflowResponse:
    try:
        workflow = await service.get_workflow(workspace_id, workflow_id, current_user.id)
    except Exception as error:  # noqa: BLE001
        raise _map_spec_error(error) from None
    return SpecWorkflowResponse.model_validate(workflow)


@router.get(
    "/workflows/{workflow_id}/phases/{phase}/artifacts",
    response_model=SpecArtifactListResponse,
)
async def list_spec_artifacts(
    workspace_id: UUID,
    workflow_id: UUID,
    phase: SpecPhaseName,
    current_user: User = CURRENT_USER_DEP,
    service: SpecKitService = SPECKIT_SERVICE_DEP,
) -> SpecArtifactListResponse:
    try:
        items = await service.list_phase_artifacts(
            workspace_id, workflow_id, phase, current_user.id
        )
    except Exception as error:  # noqa: BLE001
        raise _map_spec_error(error) from None
    return SpecArtifactListResponse(
        phase=phase,
        items=[SpecArtifactItem(name=name, path=path) for name, path in items],
    )


@router.get(
    "/workflows/{workflow_id}/phases/{phase}/artifact",
    response_model=SpecArtifactResponse,
)
async def get_spec_artifact(
    workspace_id: UUID,
    workflow_id: UUID,
    phase: SpecPhaseName,
    path: str | None = Query(default=None),
    current_user: User = CURRENT_USER_DEP,
    service: SpecKitService = SPECKIT_SERVICE_DEP,
) -> SpecArtifactResponse:
    try:
        resolved, content = await service.read_artifact(
            workspace_id, workflow_id, phase, current_user.id, rel_path=path
        )
    except Exception as error:  # noqa: BLE001
        raise _map_spec_error(error) from None
    return SpecArtifactResponse(phase=phase, path=resolved, content=content)


@router.get(
    "/workflows/{workflow_id}/phases/analyze/questions",
    response_model=OpenQuestionsResponse,
)
async def get_analyze_questions(
    workspace_id: UUID,
    workflow_id: UUID,
    current_user: User = CURRENT_USER_DEP,
    service: SpecKitService = SPECKIT_SERVICE_DEP,
) -> OpenQuestionsResponse:
    try:
        questions = await service.get_open_questions(workspace_id, workflow_id, current_user.id)
    except Exception as error:  # noqa: BLE001
        raise _map_spec_error(error) from None
    items: list[OpenQuestion] = []
    for item in questions:
        try:
            items.append(OpenQuestion.model_validate(item))
        except ValueError:
            # Skip malformed entries so a bad open-questions.json degrades gracefully.
            continue
    return OpenQuestionsResponse(phase="analyze", items=items)


@router.post(
    "/workflows/{workflow_id}/phases/analyze/answers",
    dependencies=[SPEC_RUN_RATE_LIMIT_DEP],
    response_model=SpecPhaseResponse,
)
async def submit_analyze_answers(
    workspace_id: UUID,
    workflow_id: UUID,
    payload: AnalyzeAnswersRequest,
    current_user: User = CURRENT_USER_DEP,
    service: SpecKitService = SPECKIT_SERVICE_DEP,
) -> SpecPhaseResponse:
    try:
        result = await service.submit_analyze_answers(
            workspace_id,
            workflow_id,
            current_user.id,
            [{"id": a.id, "answer": a.answer} for a in payload.answers],
        )
    except Exception as error:  # noqa: BLE001
        raise _map_spec_error(error) from None
    return SpecPhaseResponse.model_validate(result)


@router.post(
    "/workflows/{workflow_id}/phases/{phase}/run",
    dependencies=[SPEC_RUN_RATE_LIMIT_DEP],
    response_model=SpecPhaseResponse,
)
async def run_spec_phase(
    workspace_id: UUID,
    workflow_id: UUID,
    phase: SpecPhaseName,
    current_user: User = CURRENT_USER_DEP,
    service: SpecKitService = SPECKIT_SERVICE_DEP,
) -> SpecPhaseResponse:
    try:
        result = await service.run_phase(workspace_id, workflow_id, phase, current_user.id)
    except Exception as error:  # noqa: BLE001
        raise _map_spec_error(error) from None
    return SpecPhaseResponse.model_validate(result)


@router.post(
    "/workflows/{workflow_id}/phases/{phase}/stop",
    response_model=SpecPhaseResponse,
)
async def stop_spec_phase(
    workspace_id: UUID,
    workflow_id: UUID,
    phase: SpecPhaseName,
    current_user: User = CURRENT_USER_DEP,
    service: SpecKitService = SPECKIT_SERVICE_DEP,
) -> SpecPhaseResponse:
    try:
        result = await service.stop_phase(workspace_id, workflow_id, phase, current_user.id)
    except Exception as error:  # noqa: BLE001
        raise _map_spec_error(error) from None
    return SpecPhaseResponse.model_validate(result)


@router.post(
    "/workflows/{workflow_id}/phases/{phase}/approve",
    response_model=SpecPhaseResponse,
)
async def approve_spec_phase(
    workspace_id: UUID,
    workflow_id: UUID,
    phase: SpecPhaseName,
    current_user: User = CURRENT_USER_DEP,
    service: SpecKitService = SPECKIT_SERVICE_DEP,
) -> SpecPhaseResponse:
    try:
        result = await service.approve_phase(workspace_id, workflow_id, phase, current_user.id)
    except Exception as error:  # noqa: BLE001
        raise _map_spec_error(error) from None
    return SpecPhaseResponse.model_validate(result)


@router.post(
    "/workflows/{workflow_id}/verify",
    response_model=VerificationRunResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[SPEC_RUN_RATE_LIMIT_DEP],
)
async def verify_spec_implement(
    workspace_id: UUID,
    workflow_id: UUID,
    current_user: User = CURRENT_USER_DEP,
    service: SpecKitService = SPECKIT_SERVICE_DEP,
) -> VerificationRunResponse:
    """(Re)run verification of the ``implement`` phase while it awaits review."""
    try:
        run = await service.verify_implement(workspace_id, workflow_id, current_user.id)
    except Exception as error:  # noqa: BLE001
        raise _map_spec_error(error) from None
    return VerificationRunResponse.model_validate(run)


@router.post(
    "/workflows/{workflow_id}/pull-request",
    response_model=SpecPullRequestSummary,
    status_code=status.HTTP_201_CREATED,
    dependencies=[SANDBOX_RATE_LIMIT_DEP],
)
async def open_spec_pull_request(
    workspace_id: UUID,
    workflow_id: UUID,
    response: Response,
    current_user: User = CURRENT_USER_DEP,
    service: SpecKitService = SPECKIT_SERVICE_DEP,
) -> SpecPullRequestSummary:
    """Commit the verified worktree, push its branch and open (or return) the workflow's PR."""
    try:
        pr, created = await service.open_pull_request(workspace_id, workflow_id, current_user.id)
    except Exception as error:  # noqa: BLE001
        raise _map_spec_error(error) from None
    if not created:
        response.status_code = status.HTTP_200_OK
    return SpecPullRequestSummary.model_validate(pr)


@router.post(
    "/workflows/{workflow_id}/phases/{phase}/request-changes",
    dependencies=[SPEC_RUN_RATE_LIMIT_DEP],
    response_model=SpecPhaseResponse,
)
async def request_spec_changes(
    workspace_id: UUID,
    workflow_id: UUID,
    phase: SpecPhaseName,
    payload: RequestChangesRequest,
    current_user: User = CURRENT_USER_DEP,
    service: SpecKitService = SPECKIT_SERVICE_DEP,
) -> SpecPhaseResponse:
    try:
        result = await service.request_changes(
            workspace_id, workflow_id, phase, current_user.id, payload.notes
        )
    except Exception as error:  # noqa: BLE001
        raise _map_spec_error(error) from None
    return SpecPhaseResponse.model_validate(result)


@router.post("/workflows/{workflow_id}/qa/approve", response_model=SpecWorkflowResponse)
async def approve_spec_qa(
    workspace_id: UUID,
    workflow_id: UUID,
    payload: SpecQaApproveRequest,
    current_user: User = CURRENT_USER_DEP,
    service: SpecKitService = SPECKIT_SERVICE_DEP,
) -> SpecWorkflowResponse:
    """Approve the QA probes a workflow waits on before ``implement`` (owner only). The body
    may carry the list as the owner edited it; it passes the same probe validation."""
    edits = (
        [probe.model_dump() for probe in payload.probes] if payload.probes is not None else None
    )
    try:
        workflow = await service.approve_qa(
            workspace_id, workflow_id, current_user.id, edits, payload.agent_run_id
        )
    except Exception as error:  # noqa: BLE001
        raise _map_spec_error(error) from None
    return SpecWorkflowResponse.model_validate(workflow)


@router.post(
    "/workflows/{workflow_id}/qa/retry",
    dependencies=[SPEC_RUN_RATE_LIMIT_DEP],
    response_model=SpecWorkflowResponse,
)
async def retry_spec_qa(
    workspace_id: UUID,
    workflow_id: UUID,
    current_user: User = CURRENT_USER_DEP,
    service: SpecKitService = SPECKIT_SERVICE_DEP,
) -> SpecWorkflowResponse:
    """Start the workflow's QA run again (owner only); an earlier list is dropped."""
    try:
        workflow = await service.retry_qa(workspace_id, workflow_id, current_user.id)
    except Exception as error:  # noqa: BLE001
        raise _map_spec_error(error) from None
    return SpecWorkflowResponse.model_validate(workflow)
