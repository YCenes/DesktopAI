from contextlib import asynccontextmanager
from dataclasses import asdict
import hmac
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from nova import __version__
from nova.application.health import HealthService
from nova.application.text_processing import TextProcessingService
from nova.api.text_schemas import ErrorResponse, TextRequest, TextResponse
from nova.domain.text import TextError
from nova.domain.routing import public as public_routing
from nova.infrastructure.config import Settings
from nova.infrastructure.task_runtime import TaskRuntime
from nova.domain.tasks import TaskError
from nova.api.task_schemas import FakeActionPayload, WindowsActionPayload, WindowsCommandPayload, ApprovalDecisionPayload, TaskView, TaskList
from nova.application.windows_commands import command_action
from nova.api.plan_schemas import PreparePlan,PlanRevision,PlanView,PlanList,RecoveryView
from nova.api.plan_schemas import PlannerSettings,PlannerGoal,PlannerStart,PlannerView,InstructionPlannerView,InstructionInspect,InstructionRecordView,InstructionDetail
from nova.api.plan_schemas import SkillList,SkillView,SkillPrepare
from nova.api.capability_schemas import CapabilityView,CapabilityStart,CapabilityAccept,InstructionCapabilityView
from nova.api.skill_import_schemas import ImportFile,ImportPreview,InstructionImportPreview,AdmitImport,ChangeImport,EnableImport
from nova.api.plan_schemas import ImportedRecordView
from nova.api.system_schemas import EmptyPayload
from nova.api.mcp_schemas import McpState,ServerAdmit,ToolAdmit,ToolEnable,McpPermission,McpPreviewRequest,McpPreview,McpSubmit
from nova.application.planner import PlannerService
from nova.infrastructure.chat_runtime import ChatRuntime
from nova.domain.llm import ProviderError
from nova.api.chat_schemas import CloudSettingsRequest, ChatRequest, ChatView, CloudStateView
from nova.api.voice_schemas import VoiceCommand, VoiceVolume, VoiceView, VoiceOutputRequest, VoiceOutputView
from nova.application.voice import VoiceService
from nova.domain.voice import VoiceError
from nova.integrations.local_audio import LocalAudio
from nova.integrations.local_speech import LocalSpeech
from nova.application.wake import WakeService
from nova.integrations.wake_listener import WakeListener, available_memory_mib
from nova.integrations.wake_poc import DEFAULT_PHRASE
from nova.api.wake_schemas import WakeRequest, WakeView
from nova.integrations.wake_memory import memory_resources
from nova.infrastructure.resource_journal import ResourceJournal
from nova.api.voice_schemas import VoiceMemoryRequest, VoiceMemoryView
from nova.api.application_permission_schemas import VerifyApp, VerifyInstallation, GrantApp, RevokeApp, AppPermissionView, VerifiedAppView, AppPermissionList


def error_response(code: str, message: str, status: int, request_id: str) -> JSONResponse:
    return JSONResponse(
        ErrorResponse(error_code=code, message=message, request_id=request_id).model_dump(),
        status_code=status,
    )


class LocalSessionBoundary:
    def __init__(self, app: ASGIApp, settings: Settings) -> None:
        self.app = app
        self.settings = settings

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request_id = str(uuid4())
        scope.setdefault("state", {})["request_id"] = request_id
        headers = scope["headers"]

        def values(name: bytes) -> list[bytes]:
            return [value for key, value in headers if key.lower() == name]

        if values(b"host") != [self.settings.authority.encode("ascii")]:
            response = error_response("INVALID_HOST", "Backend adresi kabul edilmedi.", 400, request_id)
        elif values(b"origin"):
            response = error_response("ORIGIN_FORBIDDEN", "Bu istemci kaynağına izin verilmiyor.", 403, request_id)
        elif scope.get("query_string"):
            response = error_response("QUERY_FORBIDDEN", "URL parametreleri kabul edilmiyor.", 400, request_id)
        else:
            auth = values(b"authorization")
            expected = f"Bearer {self.settings.session_token}".encode("ascii")
            if len(auth) != 1 or not hmac.compare_digest(auth[0], expected):
                response = error_response("SESSION_UNAUTHORIZED", "Oturum doğrulanamadı.", 401, request_id)
            else:
                # Kimlik doğrulamasından sonra, JSON parse edilmeden önce sınırlı body.
                if scope["method"] == "POST":
                    body = bytearray()
                    while True:
                        chunk = await receive()
                        if chunk["type"] == "http.disconnect":
                            return
                        data = chunk.get("body", b"")
                        limit=81920 if scope.get('path')=='/api/v1/plans/filesystem/content-stage' else 16384
                        if len(body) + len(data) > limit:
                            response = error_response("REQUEST_TOO_LARGE", "İstek boyutu izin verilen sınırı aşıyor.", 413, request_id)
                            await response(scope, receive, send)
                            return
                        body.extend(data)
                        if not chunk.get("more_body", False):
                            break
                    consumed = False

                    async def limited_receive():
                        nonlocal consumed
                        if not consumed:
                            consumed = True
                            return {"type": "http.request", "body": bytes(body), "more_body": False}
                        return await receive()

                    await self.app(scope, limited_receive, send)
                    return
                await self.app(scope, receive, send)
                return
        await response(scope, receive, send)


class HealthResponse(BaseModel):
    api_version: str = "1"
    app_version: str = __version__
    status: str = "ok"


class ReadinessResponse(BaseModel):
    api_version: str = "1"
    status: str = "ready"


def create_app(settings: Settings, *, native_diagnostic=None) -> FastAPI:
    health = HealthService()
    text_service = TextProcessingService()
    tasks = TaskRuntime(settings.task_database,settings.windows_tools_config,managed=True,temporary=settings.windows_tools_temporary)
    chat = ChatRuntime(settings.budget_database,settings.chat_mode,settings.gateway_api_key,
                       roots=lambda:tuple(tasks.get().registry.windows.roots),mcp_repositories=lambda:tuple(tasks.get().mcp.github.credential()['repositories']))
    journal = ResourceJournal()
    voice = VoiceService(LocalAudio(), LocalSpeech(stt_model=settings.voice_stt_model,profile=settings.voice_stt_profile, journal=journal), chat.get)
    voice.audio.journal = journal
    def listener(*args, **kwargs):
        plan=native_diagnostic.take() if native_diagnostic is not None else None
        return WakeListener(*args, **kwargs, journal=journal, native_diagnostic=plan)
    wake = WakeService(voice, listener, available_memory_mib, DEFAULT_PHRASE.title(),memory_resources=memory_resources, journal=journal)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        health.ready = True
        try:
            yield
        finally:
            health.ready = False
            wake.close()
            voice.close()
            if planner_instance is not None:planner_instance.close()
            tasks.close()
            chat.close()

    app = FastAPI(
        title="NOVA yerel backend", version=__version__, lifespan=lifespan,
        docs_url=None, redoc_url=None, openapi_url=None,
    )
    app.state.health = health
    app.state.tasks = tasks

    def permission_manager(request: Request):
        supplied=request.headers.getlist('x-can-permission-token')
        if settings.permission_management_token is None or len(supplied)!=1 or not hmac.compare_digest(supplied[0],settings.permission_management_token):
            raise TaskError('APP_MANAGEMENT_FORBIDDEN','Uygulama izinleri yalnız güvenilir ana pencere üzerinden yönetilebilir.',403)
        tasks.get()
        return tasks.app_permissions

    def mcp(request):
        permission_manager(request)
        return tasks.get().mcp

    from nova.api import filesystem_schemas as fs
    def filesystem(request):
        permission_manager(request)
        return tasks.get().filesystem
    @app.get('/api/v1/plans/filesystem/state',response_model=fs.State)
    def fs_state(request:Request):return filesystem(request).state()
    @app.post('/api/v1/plans/filesystem/root-preview',response_model=fs.RootPreview)
    def fs_root_preview(request:Request,payload:fs.RootPreviewRequest):return filesystem(request).root_preview(**payload.model_dump())
    @app.post('/api/v1/plans/filesystem/root-admit',response_model=fs.State)
    def fs_root_admit(request:Request,payload:fs.Ticket):return filesystem(request).admit(payload.ticket)
    @app.post('/api/v1/plans/filesystem/permissions',response_model=fs.State)
    def fs_permissions(request:Request,payload:fs.RootConfigure):return filesystem(request).configure(**payload.model_dump())
    @app.post('/api/v1/plans/filesystem/select',response_model=fs.Selection)
    def fs_select(request:Request,payload:fs.Select):return filesystem(request).select(**payload.model_dump())
    @app.post('/api/v1/plans/filesystem/content-stage',response_model=fs.Staged)
    def fs_stage(request:Request,payload:fs.Stage):return filesystem(request).stage(payload.text)
    @app.post('/api/v1/plans/filesystem/content',response_model=fs.Content)
    def fs_content(request:Request,payload:fs.Ticket):return filesystem(request).get_content(payload.ticket)
    @app.post('/api/v1/plans/filesystem/preview',response_model=fs.Preview)
    def fs_preview(request:Request,payload:fs.PreviewRequest):return filesystem(request).preview(payload.tool_id,payload.arguments.model_dump())
    @app.post('/api/v1/plans/filesystem/submit',response_model=TaskView)
    def fs_submit(request:Request,payload:fs.Submit):return filesystem(request).submit(payload.ticket,payload.request_id)
    @app.post('/api/v1/plans/filesystem/goal',response_model=fs.Preview)
    def fs_goal(request:Request,payload:fs.Goal):return filesystem(request).prepare_goal(**payload.model_dump())
    @app.post('/api/v1/plans/filesystem/task-paths',response_model=fs.Paths)
    def fs_task_paths(request:Request,payload:fs.TaskId):return filesystem(request).task_paths(payload.task_id)
    @app.post('/api/v1/plans/filesystem/task',response_model=TaskView)
    def fs_task(request:Request,payload:fs.TaskId):
        service=filesystem(request);value=service.tasks.view(payload.task_id)
        from nova.domain.filesystem import TOOLS
        if value['action']['tool_id'] not in TOOLS:raise TaskError('FS_TASK_INVALID','Bu görev bir dosya işlemi değil.')
        return value
    @app.post('/api/v1/plans/filesystem/history',response_model=TaskList)
    def fs_history(request:Request,payload:fs.History):return filesystem(request).tasks.history(False,before=payload.cursor)

    from nova.api.github_schemas import GithubState,CredentialSave,CredentialRemove,GithubToolAdmit,GithubToolEnable,GithubPreviewRequest,GithubPreview
    @app.get('/api/v1/plans/mcp/github/state',response_model=GithubState)
    def github_state(request:Request):return mcp(request).github.state()
    @app.post('/api/v1/plans/mcp/github/credential',response_model=GithubState)
    def github_credential(request:Request,payload:CredentialSave):return mcp(request).github.save(payload.revision,payload.secret,payload.repositories)
    @app.post('/api/v1/plans/mcp/github/credential-remove',response_model=GithubState)
    def github_credential_remove(request:Request,payload:CredentialRemove):return mcp(request).github.remove(payload.revision)
    @app.post('/api/v1/plans/mcp/github/server-admit',response_model=GithubState)
    def github_server_admit(request:Request,payload:ServerAdmit):return mcp(request).github.admit_server(payload.config_sha256)
    @app.post('/api/v1/plans/mcp/github/connect',response_model=GithubState)
    def github_connect(request:Request,payload:EmptyPayload):return mcp(request).github.connect()
    @app.post('/api/v1/plans/mcp/github/discover',response_model=GithubState)
    def github_discover(request:Request,payload:EmptyPayload):return mcp(request).github.discover()
    @app.post('/api/v1/plans/mcp/github/list-tools',response_model=GithubState)
    def github_list_tools(request:Request,payload:EmptyPayload):return mcp(request).github.listing()
    @app.post('/api/v1/plans/mcp/github/tool-admit',response_model=GithubState)
    def github_tool_admit(request:Request,payload:GithubToolAdmit):return mcp(request).github.admit_tool(payload.name,payload.contract_sha256)
    @app.post('/api/v1/plans/mcp/github/tool-enable',response_model=GithubState)
    def github_tool_enable(request:Request,payload:GithubToolEnable):return mcp(request).github.enable(payload.name,payload.revision,payload.enabled)
    @app.post('/api/v1/plans/mcp/github/permission',response_model=GithubState)
    def github_permission(request:Request,payload:McpPermission):return mcp(request).github.grant(payload.revision,payload.enabled)
    @app.post('/api/v1/plans/mcp/github/preview',response_model=GithubPreview)
    def github_preview(request:Request,payload:GithubPreviewRequest):return mcp(request).github.preview(payload.name,payload.parameters)
    @app.post('/api/v1/plans/mcp/github/submit',response_model=TaskView)
    def github_submit(request:Request,payload:McpSubmit):return mcp(request).github.submit(payload.ticket,payload.request_id)
    @app.post('/api/v1/plans/mcp/github/disconnect',response_model=GithubState)
    def github_disconnect(request:Request,payload:EmptyPayload):return mcp(request).github.disconnect()

    @app.get('/api/v1/plans/mcp/state',response_model=McpState)
    def mcp_state(request:Request):return mcp(request).state()
    @app.post('/api/v1/plans/mcp/server-admit',response_model=McpState)
    def mcp_admit_server(request:Request,payload:ServerAdmit):return mcp(request).admit_server(payload.config_sha256)
    @app.post('/api/v1/plans/mcp/connect',response_model=McpState)
    def mcp_connect(request:Request,payload:EmptyPayload):return mcp(request).connect()
    @app.post('/api/v1/plans/mcp/discover',response_model=McpState)
    def mcp_discover(request:Request,payload:EmptyPayload):return mcp(request).discover()
    @app.post('/api/v1/plans/mcp/list-tools',response_model=McpState)
    def mcp_list_tools(request:Request,payload:EmptyPayload):return mcp(request).listing()
    @app.post('/api/v1/plans/mcp/tool-admit',response_model=McpState)
    def mcp_admit_tool(request:Request,payload:ToolAdmit):return mcp(request).admit_tool(payload.name,payload.contract_sha256)
    @app.post('/api/v1/plans/mcp/tool-enable',response_model=McpState)
    def mcp_enable(request:Request,payload:ToolEnable):return mcp(request).enable(payload.name,payload.revision,payload.enabled)
    @app.post('/api/v1/plans/mcp/permission',response_model=McpState)
    def mcp_permission(request:Request,payload:McpPermission):return mcp(request).grant(payload.revision,payload.enabled)
    @app.post('/api/v1/plans/mcp/preview',response_model=McpPreview)
    def mcp_preview(request:Request,payload:McpPreviewRequest):return mcp(request).preview(payload.name,payload.parameters.model_dump())
    @app.post('/api/v1/plans/mcp/submit',response_model=TaskView)
    def mcp_submit(request:Request,payload:McpSubmit):return mcp(request).submit(payload.ticket,payload.request_id)
    @app.post('/api/v1/plans/mcp/disconnect',response_model=McpState)
    def mcp_disconnect(request:Request,payload:EmptyPayload):return mcp(request).disconnect()

    planner_instance=None
    def capabilities(request,profile='ordinary'):
        permission_manager(request)
        return getattr(chat.get(),'instruction_capabilities' if profile=='instruction' else 'capabilities')

    @app.get('/api/v1/plans/capability/state',response_model=CapabilityView)
    def capability_state(request:Request):return capabilities(request).state()

    @app.post('/api/v1/plans/capability/prepare',response_model=CapabilityView)
    def capability_prepare(request:Request,payload:EmptyPayload):return capabilities(request).prepare()

    @app.post('/api/v1/plans/capability/start',response_model=CapabilityView)
    def capability_start(request:Request,payload:CapabilityStart):return capabilities(request).start(payload.operation_id,payload.authorization_id)

    @app.post('/api/v1/plans/capability/accept',response_model=CapabilityView)
    def capability_accept(request:Request,payload:CapabilityAccept):return capabilities(request).accept(payload.operation_id)

    @app.get('/api/v1/plans/instruction-capability/state',response_model=InstructionCapabilityView)
    def instruction_capability_state(request:Request):return capabilities(request,'instruction').state()

    @app.post('/api/v1/plans/instruction-capability/prepare',response_model=InstructionCapabilityView)
    def instruction_capability_prepare(request:Request,payload:EmptyPayload):return capabilities(request,'instruction').prepare()

    @app.post('/api/v1/plans/instruction-capability/start',response_model=InstructionCapabilityView)
    def instruction_capability_start(request:Request,payload:CapabilityStart):return capabilities(request,'instruction').start(payload.operation_id,payload.authorization_id)

    @app.post('/api/v1/plans/instruction-capability/accept',response_model=InstructionCapabilityView)
    def instruction_capability_accept(request:Request,payload:CapabilityAccept):return capabilities(request,'instruction').accept(payload.operation_id)

    def planner(request):
        nonlocal planner_instance
        permission_manager(request)
        # Composition only; provider/ledger/admission remain ChatService-owned.
        with chat.lock:
            if planner_instance is None:planner_instance=PlannerService(chat.get(),tasks.get().plans)
            return planner_instance

    @app.get('/api/v1/plans/planner/state',response_model=PlannerView|InstructionPlannerView)
    def planner_state(request:Request):return planner(request).base()

    @app.post('/api/v1/plans/planner/configure',response_model=PlannerView|InstructionPlannerView)
    def planner_configure(request:Request,payload:PlannerSettings):return planner(request).configure(payload.enabled)

    @app.post('/api/v1/plans/planner/inspect',response_model=PlannerView|InstructionPlannerView)
    def planner_inspect(request:Request,payload:PlannerGoal):return planner(request).inspect(payload.goal)

    @app.post('/api/v1/plans/planner/instruction-inspect',response_model=PlannerView|InstructionPlannerView)
    def instruction_inspect(request:Request,payload:InstructionInspect):return planner(request).inspect_instruction(payload.goal,payload.skill_id,payload.revision)

    @app.get('/api/v1/plans/instruction-skills/{skill_id}',response_model=InstructionDetail)
    def instruction_detail(request:Request,skill_id:str):
        permission_manager(request)
        return tasks.get().plans.skills.instruction_detail(skill_id)

    @app.post('/api/v1/plans/skill-suggestions',response_model=SkillList)
    def skill_suggestions(request:Request,payload:PlannerGoal):
        permission_manager(request)
        return tasks.get().plans.skills.suggestions(payload.goal)

    @app.post('/api/v1/plans/planner/start',response_model=PlannerView|InstructionPlannerView)
    def planner_start(request:Request,payload:PlannerStart):return planner(request).start(payload.goal,payload.ticket,payload.request_id)

    @app.get('/api/v1/plans/planner/requests/{rid}',response_model=PlannerView|InstructionPlannerView)
    def planner_get(request:Request,rid:str):return planner(request).view(rid)

    @app.post('/api/v1/plans/planner/requests/{rid}/cancel',response_model=PlannerView|InstructionPlannerView)
    def planner_cancel(request:Request,rid:str,payload:EmptyPayload):return planner(request).view(rid,True)

    @app.get('/api/v1/plans/skills',response_model=SkillList)
    def list_skills(request:Request):
        permission_manager(request)
        return tasks.get().plans.skills.listing()

    @app.post('/api/v1/plans/skill-imports/preview',response_model=ImportPreview|InstructionImportPreview)
    def preview_import(request:Request,payload:ImportFile):
        permission_manager(request)
        return tasks.get().plans.skills.imports.preview(payload.text,payload.source_name)

    @app.post('/api/v1/plans/skill-imports/admit',response_model=ImportedRecordView|InstructionRecordView)
    def admit_import(request:Request,payload:AdmitImport):
        permission_manager(request)
        return tasks.get().plans.skills.imports.admit(payload.ticket,payload.replace)

    @app.post('/api/v1/plans/skill-imports/enabled',response_model=ImportedRecordView|InstructionRecordView)
    def enable_import(request:Request,payload:EnableImport):
        permission_manager(request)
        return tasks.get().plans.skills.imports.change(payload.skill_id,payload.version,payload.manifest_sha256,payload.revision,enabled=payload.enabled)

    @app.post('/api/v1/plans/skill-imports/archive',response_model=ImportedRecordView|InstructionRecordView)
    def archive_import(request:Request,payload:ChangeImport):
        permission_manager(request)
        return tasks.get().plans.skills.imports.change(payload.skill_id,payload.version,payload.manifest_sha256,payload.revision,archive=True)

    @app.get('/api/v1/plans/skills/{skill_id}',response_model=SkillView|ImportedRecordView|InstructionRecordView)
    def get_skill(request:Request,skill_id:str):
        permission_manager(request)
        return tasks.get().plans.skills.detail(skill_id)

    @app.post('/api/v1/plans/skills/{skill_id}/prepare',response_model=PlanView)
    def prepare_skill(request:Request,skill_id:str,payload:SkillPrepare):
        permission_manager(request)
        return tasks.get().plans.skills.prepare(skill_id,payload.version,payload.manifest_sha256,payload.inputs.model_dump(),revision=payload.revision)

    @app.post('/api/v1/plans/prepare',response_model=PlanView)
    def prepare_plan(request:Request,payload:PreparePlan):
        permission_manager(request)
        return tasks.get().plans.prepare(payload.goal,payload.drive)

    @app.get('/api/v1/plans',response_model=PlanList)
    def list_plans(request:Request):
        permission_manager(request)
        return tasks.get().plans.listing()

    @app.get('/api/v1/plans/{plan_id}',response_model=PlanView)
    def get_plan(request:Request,plan_id:str):
        permission_manager(request)
        return tasks.get().plans.view(plan_id)

    @app.get('/api/v1/plans/{plan_id}/recovery',response_model=RecoveryView)
    def get_recovery(request:Request,plan_id:str):
        permission_manager(request)
        return tasks.get().plans.recovery.view(plan_id)

    @app.post('/api/v1/plans/{plan_id}/recovery/prepare',response_model=RecoveryView)
    def prepare_recovery(request:Request,plan_id:str,payload:PlanRevision):
        permission_manager(request)
        return tasks.get().plans.recovery.prepare(plan_id,payload.revision)

    @app.post('/api/v1/plans/{plan_id}/recovery/submit',response_model=RecoveryView)
    def submit_recovery(request:Request,plan_id:str,payload:PlanRevision):
        permission_manager(request)
        return tasks.get().plans.recovery.submit(plan_id,payload.revision)

    @app.post('/api/v1/plans/{plan_id}/submit',response_model=PlanView)
    def submit_plan(request:Request,plan_id:str,payload:PlanRevision):
        permission_manager(request)
        return tasks.get().plans.submit(plan_id,payload.revision)

    @app.post('/api/v1/plans/{plan_id}/cancel',response_model=PlanView)
    def cancel_plan(request:Request,plan_id:str,payload:PlanRevision):
        permission_manager(request)
        return tasks.get().plans.cancel(plan_id,payload.revision)

    @app.get('/api/v1/application-permissions',response_model=AppPermissionList)
    def application_permissions(request:Request):
        return permission_manager(request).listing()

    @app.post('/api/v1/application-permissions/verify',response_model=VerifiedAppView)
    def verify_application(request:Request,payload:VerifyInstallation):
        return permission_manager(request).verify(payload.app_id,payload.installation_kind)

    def publish_permission_change(manager, state):
        try: tasks.get().invalidate_windows_approvals()
        except Exception:
            manager.last_error='APP_APPROVAL_REFRESH_REQUIRED'
            return manager.view(state['app_id'])
        return state

    @app.post('/api/v1/application-permissions/grant',response_model=AppPermissionView)
    def grant_application(request:Request,payload:GrantApp):
        manager=permission_manager(request)
        return publish_permission_change(manager,manager.grant(payload.receipt_id,payload.revision,payload.app_id,payload.risk_acknowledged))

    @app.post('/api/v1/application-permissions/revoke',response_model=AppPermissionView)
    def revoke_application(request:Request,payload:RevokeApp):
        manager=permission_manager(request)
        return publish_permission_change(manager,manager.revoke(payload.app_id,payload.revision))
    app.state.chat = chat
    app.state.voice = voice
    app.state.wake = wake

    from nova.api.system_schemas import SystemPermissionView,SystemPermissionChange
    @app.get('/api/v1/system-permissions',response_model=SystemPermissionView)
    def system_permissions(request:Request):
        permission_manager(request)
        return tasks.get().registry.windows.system_permissions.view()

    @app.post('/api/v1/system-permissions',response_model=SystemPermissionView)
    def configure_system_permissions(request:Request,payload:SystemPermissionChange):
        permission_manager(request)
        state=tasks.get().registry.windows.system_permissions.configure(**payload.model_dump())
        tasks.get().invalidate_windows_approvals()
        return state

    @app.get('/api/v1/voice/memory',response_model=VoiceMemoryView)
    def voice_memory_state():
        return voice.memory_view()

    @app.post('/api/v1/voice/memory',response_model=VoiceMemoryView)
    def configure_voice_memory(payload:VoiceMemoryRequest):
        return voice.set_memory_mode(payload.mode)

    @app.get('/api/v1/wake',response_model=WakeView)
    def wake_status():
        return wake.view()

    @app.post('/api/v1/wake',response_model=WakeView | VoiceView)
    def wake_command(payload: WakeRequest):
        if payload.operation=='capture':return wake.capture(payload.event_id,payload.session_id)
        if payload.operation=='heartbeat':return wake.heartbeat(payload.indicator)
        return wake.configure(payload.operation=='enable', payload.indicator)

    @app.exception_handler(VoiceError)
    async def voice_error(request: Request, exc: VoiceError):
        return error_response(exc.code, exc.message, 409, request.state.request_id)

    @app.get('/api/v1/voice', response_model=VoiceView)
    def voice_status():
        return voice.view()

    @app.post('/api/v1/voice', response_model=VoiceView)
    def voice_command(payload: VoiceCommand):
        if payload.operation=='confirm':return voice.confirm(payload.session_id,payload.text)
        if payload.operation == 'test':
            return voice.test_speech(payload.session_id)
        if payload.operation == 'start':
            return voice.start(payload.session_id)
        if payload.operation == 'stop':
            return voice.stop(payload.session_id)
        return voice.cancel(payload.session_id, interrupt_only=payload.operation == 'interrupt')

    @app.post('/api/v1/voice/volume', response_model=VoiceView)
    def voice_volume(payload: VoiceVolume):
        return voice.set_volume(payload.volume)

    @app.get('/api/v1/voice/output', response_model=VoiceOutputView)
    def voice_output_state():
        return voice.output_state()

    @app.post('/api/v1/voice/output', response_model=VoiceOutputView)
    def voice_output_select(payload: VoiceOutputRequest):
        return voice.select_output(payload.device_id)

    @app.get('/api/v1/voice/input',response_model=VoiceOutputView)
    def voice_input_state():return voice.input_state()

    @app.post('/api/v1/voice/input',response_model=VoiceOutputView)
    def voice_input_select(payload: VoiceOutputRequest):return voice.select_input(payload.device_id)

    @app.exception_handler(ProviderError)
    async def provider_error(request: Request, exc: ProviderError):
        return error_response(exc.code,exc.message,409,request.state.request_id)

    @app.get('/api/v1/cloud/settings',response_model=CloudStateView)
    def cloud_settings():
        return chat.get().state()

    @app.post('/api/v1/cloud/settings',response_model=CloudStateView)
    def update_cloud_settings(payload: CloudSettingsRequest):
        return chat.get().configure(payload.enabled,payload.model_id,payload.monthly_usd,payload.per_task_usd,payload.routing_fallback)

    @app.post('/api/v1/chat',response_model=ChatView)
    def start_chat(payload: ChatRequest):
        return chat.get().start(payload.request_id,payload.text)

    @app.get('/api/v1/chat/{request_id}',response_model=ChatView)
    def get_chat(request_id: str):
        return chat.get().view(request_id)

    @app.post('/api/v1/chat/{request_id}/cancel',response_model=ChatView)
    def cancel_chat(request_id: str):
        return chat.get().cancel(request_id)

    @app.post('/api/v1/cloud/clear')
    def clear_chat():
        chat.get().clear()
        return {'cleared':True}

    @app.exception_handler(TaskError)
    async def task_error(request: Request, exc: TaskError):
        return error_response(exc.code, exc.message, exc.status, request.state.request_id)

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException):
        code, message = {
            404: ("NOT_FOUND", "İstenen API yolu bulunamadı."),
            405: ("METHOD_NOT_ALLOWED", "Bu işleme izin verilmiyor."),
        }.get(exc.status_code, ("API_ERROR", "API isteği tamamlanamadı."))
        return error_response(code, message, exc.status_code, request.state.request_id)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        if any(error["type"] == "string_too_long" and error["loc"] == ("body", "text") for error in exc.errors()):
            return error_response("TEXT_TOO_LONG", "Mesaj en fazla 1.024 karakter olabilir.", 422, request.state.request_id)
        return error_response("INVALID_REQUEST", "İstek biçimi geçersiz.", 422, request.state.request_id)

    @app.exception_handler(TextError)
    async def text_error(request: Request, exc: TextError):
        return error_response(exc.code, exc.message, 422, request.state.request_id)

    @app.exception_handler(Exception)
    async def internal_error(request: Request, exc: Exception):
        return error_response("INTERNAL_ERROR", "Backend isteği tamamlanamadı.", 500, request.state.request_id)

    @app.get("/api/v1/health", response_model=HealthResponse)
    def get_health() -> HealthResponse:
        return HealthResponse()

    @app.get("/api/v1/ready", response_model=ReadinessResponse, responses={503: {"description": "Hazır değil"}})
    def get_readiness(request: Request):
        if not health.ready:
            return error_response("NOT_READY", "Backend henüz hazır değil.", 503, request.state.request_id)
        return ReadinessResponse()

    @app.post("/api/v1/text", response_model=TextResponse,
              responses={code: {"model": ErrorResponse} for code in (400, 401, 403, 413, 422, 500)})
    def process_text(payload: TextRequest) -> TextResponse:
        # Same canonical resolver as chat; this endpoint never invokes a provider.
        result, decision, _ = text_service.resolve(
            payload.text, lambda: tuple(tasks.get().registry.windows.roots), lambda:tuple(tasks.get().mcp.github.credential()['repositories']))
        return TextResponse(**asdict(result), routing=public_routing(decision))

    @app.post("/api/v1/tasks", response_model=TaskView)
    def create_task(payload: FakeActionPayload):
        service = tasks.get()
        return service.create(service.registry.from_dict(payload.model_dump()))

    @app.get("/api/v1/tasks", response_model=TaskList)
    def list_tasks():
        return tasks.get().history(simulated=True)

    def check_kind(task_id: str, simulated: bool):
        service=tasks.get()
        if service.view(task_id)['simulated'] is not simulated:
            raise TaskError('TASK_KIND_DENIED','Bu görev bu API kanalına ait değil.',403)
        return service

    @app.get("/api/v1/tasks/{task_id}", response_model=TaskView)
    def get_task(task_id: str):
        return check_kind(task_id,True).view(task_id)

    @app.post("/api/v1/tasks/{task_id}/approval", response_model=TaskView)
    def decide_approval(task_id: str, payload: ApprovalDecisionPayload):
        return check_kind(task_id,True).respond(task_id, payload.approval_id, payload.approve)

    @app.post("/api/v1/tasks/{task_id}/cancel", response_model=TaskView)
    def cancel_task(task_id: str):
        return check_kind(task_id,True).cancel(task_id)

    @app.post("/api/v1/tasks/{task_id}/reconcile", response_model=TaskView)
    def reconcile_task(task_id: str):
        return check_kind(task_id,True).reconcile(task_id)

    @app.post('/api/v1/windows/commands',response_model=TaskView)
    def submit_windows_command(payload: WindowsCommandPayload):
        service=tasks.get()
        action=command_action(payload.text,payload.task_id,payload.action_id,tuple(service.registry.windows.roots))
        return service.create(action)

    @app.post('/api/v1/windows/tasks',response_model=TaskView)
    def create_windows_task(payload: WindowsActionPayload):
        service=tasks.get()
        return service.create(service.registry.from_dict(payload.model_dump()))

    @app.get('/api/v1/windows/tasks',response_model=TaskList)
    def list_windows_tasks():
        return tasks.get().history(simulated=False)

    @app.get('/api/v1/windows/tasks/{task_id}',response_model=TaskView)
    def get_windows_task(task_id: str):
        return check_kind(task_id,False).view(task_id)

    @app.post('/api/v1/windows/tasks/{task_id}/approval',response_model=TaskView)
    def approve_windows_task(task_id: str,payload: ApprovalDecisionPayload):
        return check_kind(task_id,False).respond(task_id,payload.approval_id,payload.approve)

    @app.post('/api/v1/windows/tasks/{task_id}/cancel',response_model=TaskView)
    def cancel_windows_task(task_id: str):
        return check_kind(task_id,False).cancel(task_id)

    # Dıştaki sınır, auth/Host hatalarının exception ayrıntısı sızdırmasını önler.
    app.add_middleware(LocalSessionBoundary, settings=settings)
    return app
