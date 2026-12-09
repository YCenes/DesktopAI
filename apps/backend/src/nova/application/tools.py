"""Sabit typed araç kayıtları ve merkezi permission değerlendirmesi."""
from dataclasses import asdict
from nova.domain.tasks import (
    ActionRequest, OpenAppArguments, SearchFilesArguments, ToolDefinition,
    PermissionDecision, TaskError, ExecutionResult, identifier, RegisteredAppArguments, ScopedSearchArguments, OpenFileArguments, WebSearchArguments,
)
import re
from nova.domain.web_search import search_url
from nova.domain.system_tools import SYSTEM_TOOLS,MUTATIONS,argument_type,valid_arguments


class ToolRegistry:
    def __init__(self, windows=None):
        self.windows = windows
        self.mcp=None
        self.filesystem=None
        self._tools = {
            "fake.open_app": ToolDefinition("fake.open_app", ("app_id",), ("simulation.apps",),
                "simulated_launch", "high", "Yalnızca sahte uygulama açılış sonucu oluşturulur; Windows kontrol edilmez."),
            "fake.search_files": ToolDefinition("fake.search_files", ("query", "root_id"), ("simulation.files",),
                "synthetic_read", "low", "Yalnızca sabit sentetik dosya adları döner; diskte arama yapılmaz."),
        }
        if windows is not None:
            from dataclasses import fields
            for name,scope in SYSTEM_TOOLS.items():
                self._tools[name]=ToolDefinition(name,tuple(f.name for f in fields(argument_type(name))),(scope,),
                    'system_audio_mutation' if name in MUTATIONS else 'system_read','high' if name in MUTATIONS else 'low',
                    'Yalnız onaya bağlanan varsayılan sistem çıkışının sesi değiştirilir.' if name in MUTATIONS else 'Yerel sistem bilgisi sınırlı ve buluta gönderilmeden okunur.',False)
            self._tools['windows.open_app']=ToolDefinition('windows.open_app',('app_id',),('windows.apps',),
                'process_launch','high','Kayıtlı ve ayrıca izin verilmiş uygulamaya başlatma isteği iletilir. Yeni pencerenin hazır olduğu doğrulanmaz.',False)
            self._tools['windows.search_files']=ToolDefinition('windows.search_files',('root_id','query'),('windows.files',),
                'metadata_read','low','Yalnızca açıkça izinli kökte sınırlı dosya metadata araması yapılır.',False)
            self._tools['windows.open_file']=ToolDefinition('windows.open_file',('root_id','relative_path','identity'),('windows.files',),
                'viewer_launch','high','Seçilen .txt dosyası kimliği yeniden doğrulanarak izinli Not Defteri ile açılmak üzere iletilir.',False)
            self._tools['windows.web_search']=ToolDefinition('windows.web_search',('query',),('windows.web',),
                'external_search','high','Arama terimleri Google hizmetine varsayılan tarayıcı üzerinden gönderilir. Sayfa içeriği okunmaz.',False)

    def resolve(self, tool_id: str) -> ToolDefinition:
        from nova.domain.filesystem import TOOLS as FS,MODELS,MUTATIONS as FM
        if tool_id in FS:
            from dataclasses import fields
            return ToolDefinition(tool_id,tuple(x.name for x in fields(MODELS[tool_id])),('windows.filesystem.'+FS[tool_id],),'filesystem_mutation' if tool_id in FM else 'filesystem_read','high' if tool_id in FM else 'low','Tam kaynak/hedef önizlemesine bağlı yerel dosya işlemi; overwrite ve otomatik tekrar yok.',False)
        from nova.domain.github_mcp import TOOLS as GITHUB,SCOPE as GS
        if tool_id in GITHUB:return ToolDefinition(tool_id,('profile_sha256','credential_revision','server_admission_id','tool_admission_id','connection_epoch','revision','contract_sha256','parameters'),(GS,),'mcp_remote_read','low','Seçili repository bilgisi GitHub hizmetine gönderilir; sonuç yerel geçmişte tutulur.',False)
        from nova.domain.mcp import TOOLS,SCOPE
        if tool_id in TOOLS:return ToolDefinition(tool_id,('server_admission_id','tool_admission_id','connection_epoch','revision','config_sha256','contract_sha256','parameters'),(SCOPE,),'mcp_read','low','Yalnız örnek destek verileri okunur.',False)
        if tool_id not in self._tools:
            raise TaskError("TOOL_UNKNOWN", "Araç kayıtlı değil; işlem reddedildi.", 422)
        return self._tools[tool_id]

    def validate(self, action: ActionRequest) -> ToolDefinition:
        identifier(action.task_id); identifier(action.action_id)
        from nova.domain.filesystem import TOOLS as FS,arguments as fs_arguments
        if action.tool_id in FS:
            parsed=fs_arguments(action.tool_id,asdict(action.arguments))
            if type(parsed) is not type(action.arguments) or action.scope!='windows.filesystem.'+FS[action.tool_id]:raise TaskError('FS_ARGUMENTS_INVALID','Dosya sözleşmesi veya kapsamı geçersiz.',422)
            return self.resolve(action.tool_id)
        from nova.domain.github_mcp import TOOLS as GITHUB,SCOPE as GS,validate_arguments as github_arguments
        if action.tool_id in GITHUB:
            github_arguments(action.tool_id,action.arguments)
            if action.scope!=GS or self.mcp is None:raise TaskError('SCOPE_DENIED','GitHub izin kapsamı geçersiz.',403)
            self.mcp.bound(action,False);return self.resolve(action.tool_id)
        identifier(action.task_id); identifier(action.action_id)
        tool = self.resolve(action.tool_id)
        args = action.arguments
        from nova.domain.mcp import TOOLS,SCOPE,validate_arguments
        if action.tool_id in TOOLS:
            validate_arguments(action.tool_id,args)
            if action.scope!=SCOPE:raise TaskError('SCOPE_DENIED','MCP izin kapsamı uyuşmuyor.',403)
            if self.mcp is None:raise TaskError('MCP_UNAVAILABLE','MCP bağlantısı kullanılamıyor.',403)
            self.mcp.bound(action,False)
            return tool
        if action.tool_id in SYSTEM_TOOLS:
            if not valid_arguments(action.tool_id,args):raise TaskError('ARGUMENTS_INVALID','Sistem aracı argümanları geçersiz.',422)
            if action.scope!=SYSTEM_TOOLS[action.tool_id]:raise TaskError('SCOPE_DENIED','Sistem kapsamı eşleşmiyor.',403)
            return tool
        valid = (
            action.tool_id == "fake.open_app" and type(args) is OpenAppArguments and args.app_id in ("demo.editor", "demo.admin")
        ) or (
            action.tool_id == "fake.search_files" and type(args) is SearchFilesArguments
            and args.query in ("ornek", "rapor") and args.root_id == "synthetic.documents"
        )
        valid = valid or (action.tool_id=='windows.open_app' and type(args) is RegisteredAppArguments and args.app_id in ('windows.notepad','windows.explorer','windows.edge','windows.vscode'))
        valid = valid or (action.tool_id=='windows.search_files' and type(args) is ScopedSearchArguments and
            bool(re.fullmatch('[a-z][a-z0-9_-]{0,31}',args.root_id)) and 1<=len(args.query)<=64 and all(c.isalnum() or c in ' ._-' for c in args.query) and bool(args.query.strip()))
        valid = valid or (action.tool_id=='windows.open_file' and type(args) is OpenFileArguments and
            bool(re.fullmatch('[a-z][a-z0-9_-]{0,31}',args.root_id)) and 1<=len(args.relative_path)<=180 and bool(re.fullmatch('[a-f0-9]{64}',args.identity)))
        if action.tool_id=='windows.web_search' and type(args) is WebSearchArguments:
            search_url(args.query);valid=True
        if not valid:
            raise TaskError("ARGUMENTS_INVALID", "Araç argümanları desteklenmiyor.", 422)
        if action.scope not in tool.allowed_scopes:
            raise TaskError("SCOPE_DENIED", "İstenen kapsam bu araç için yetkili değil.", 403)
        return tool

    def from_dict(self, data: dict) -> ActionRequest:
        if set(data) != {"task_id", "action_id", "tool_id", "arguments", "scope"}:
            raise TaskError("INVALID_ACTION", "Eylem biçimi geçersiz.", 422)
        tool = self.resolve(data["tool_id"])
        args = data["arguments"]
        if type(args) is not dict or set(args) != set(tool.argument_schema):
            raise TaskError("ARGUMENTS_INVALID", "Araç argümanları geçersiz.", 422)
        from nova.domain.mcp import TOOLS,McpArguments
        from nova.domain.filesystem import TOOLS as FS,arguments as fs_arguments
        if tool.tool_id in FS:
            action=ActionRequest(data['task_id'],data['action_id'],data['tool_id'],fs_arguments(tool.tool_id,args),data['scope'])
            self.validate(action);return action
        from nova.domain.github_mcp import TOOLS as GITHUB,GithubArguments
        if tool.tool_id in GITHUB:
            action=ActionRequest(data['task_id'],data['action_id'],data['tool_id'],GithubArguments(**args),data['scope'])
            self.validate(action);return action
        if tool.tool_id in TOOLS:
            action=ActionRequest(data['task_id'],data['action_id'],data['tool_id'],McpArguments(**args),data['scope'])
            self.validate(action);return action
        model = argument_type(tool.tool_id) if tool.tool_id in SYSTEM_TOOLS else {'fake.open_app':OpenAppArguments,'fake.search_files':SearchFilesArguments,'windows.open_app':RegisteredAppArguments,
            'windows.search_files':ScopedSearchArguments,'windows.open_file':OpenFileArguments,'windows.web_search':WebSearchArguments}[tool.tool_id]
        action = ActionRequest(data["task_id"], data["action_id"], data["tool_id"], model(**args), data["scope"])
        self.validate(action)
        return action

    def simulate(self, action: ActionRequest) -> ExecutionResult:
        # Yalnızca ExecutionService bu adapter girişini çağırır.
        self.validate(action)
        if not action.tool_id.startswith('fake.'):
            raise TaskError('SIMULATION_ONLY','Gerçek araç simülasyon kanalından çağrılamaz.')
        if isinstance(action.arguments, OpenAppArguments):
            return ExecutionResult("succeeded", f"Simülasyon: {action.arguments.app_id} açılmış kabul edildi. Windows'ta işlem yapılmadı.")
        return ExecutionResult("succeeded", "Simülasyon: ornek-rapor.txt bulundu. Gerçek dosyalara erişilmedi.")

    def execute(self, action: ActionRequest, deadline: float, *, policy_version=None,resource_binding=None) -> ExecutionResult:
        self.validate(action)
        from nova.domain.filesystem import TOOLS as FS
        if action.tool_id in FS:return self.filesystem.execute(action,deadline,policy_version)
        if action.tool_id.startswith('fake.'):
            return self.simulate(action)
        if action.tool_id.startswith('mcp.'):
            return self.mcp.execute(action,deadline,policy_version)
        from contextlib import nullcontext
        with self.mcp.execution_lease(policy_version) if self.mcp else nullcontext():
            native_policy=self.windows.policy_version if (self.mcp and self.mcp.generation) or (self.filesystem and self.filesystem.generation) else policy_version
            if action.tool_id in SYSTEM_TOOLS:
                return self.windows.execute(action,deadline,expected_policy=native_policy,resource_binding=resource_binding)
            if self.windows.app_permissions:
                return self.windows.execute(action,deadline,expected_policy=native_policy)
            return self.windows.execute(action,deadline)



class PermissionService:
    def __init__(self, registry: ToolRegistry, version: str = "fake-policy-1"):
        self.registry, self._version = registry, version

    @property
    def version(self):
        value=self.registry.windows.policy_version if self.registry.windows else self._version
        if self.registry.filesystem and self.registry.filesystem.generation:
            from nova.domain.filesystem import digest
            value='filesystem-policy-'+digest([value,self.registry.filesystem.generation])[:32]
        if self.registry.mcp and self.registry.mcp.generation:
            from nova.domain.mcp import digest
            return 'mcp-policy-'+digest([value,self.registry.mcp.generation])[:32]
        return value

    @version.setter
    def version(self,value):
        self._version=value

    def evaluate(self, action: ActionRequest) -> PermissionDecision:
        try:
            tool = self.registry.validate(action)
        except TaskError:
            return PermissionDecision("deny", "Araç, argüman veya kapsam desteklenmiyor.", self.version, "high")
        if tool.risk not in ("low", "high"):
            return PermissionDecision("deny", "Tanımlanmayan risk için izin verilmez.", self.version, "high")
        from nova.domain.filesystem import TOOLS as FS
        if action.tool_id in FS:
            try:
                if self.registry.filesystem is None:raise TaskError('FS_UNAVAILABLE','Dosya araçları kullanılamıyor.')
                gate=self.registry.filesystem.gate
                if not gate.acquire(blocking=False):raise TaskError('FS_BUSY','Önceki dosya işlemi sürüyor; yeni işlem yürütülmedi.')
                try:self.registry.filesystem.authorize(action)
                finally:gate.release()
            except TaskError as e:return PermissionDecision('deny',e.message,self.version,tool.risk,e.code)
            return PermissionDecision('require_approval' if tool.risk=='high' else 'allow','Dosya değişimi için ayrı ekran onayı gerekir.' if tool.risk=='high' else 'Sınırlı yerel okuma izni doğrulandı.',self.version,tool.risk)
        if action.tool_id.startswith('mcp.'):
            try:self.registry.mcp.bound(action,True)
            except TaskError as error:return PermissionDecision('deny','MCP oturum izni veya araç kabulü geçerli değil.',self.version,'low',error.code)
            return PermissionDecision('allow','İzinli örnek katalog okuma.',self.version,'low')
        if not tool.simulated:
            try:
                if self.registry.windows is None:
                    raise TaskError('PERMISSION_DENIED','Windows araçları kapalı.')
                self.registry.windows.authorize(action)
            except (TaskError,OSError) as error:
                if action.tool_id in SYSTEM_TOOLS:
                    return PermissionDecision('deny','İlgili oturumluk sistem iznini ana pencereden açıkça etkinleştirin.',self.version,tool.risk,error.code if isinstance(error,TaskError) else 'SYSTEM_UNAVAILABLE')
                managed=self.registry.windows and self.registry.windows.app_permissions
                if managed:
                    return PermissionDecision('deny','Uygulama kimliği veya kapsam yetkili değil.','unavailable','high',error.code if isinstance(error,TaskError) else 'APP_VERIFICATION_UNAVAILABLE')
                return PermissionDecision('deny','Uygulama kimliği veya kapsam yetkili değil.',self.version,'high')
        decision = "require_approval" if tool.risk == "high" else "allow"
        return PermissionDecision(decision, "Yüksek risk için ekran onayı gerekli." if tool.risk == "high" else "İzinli kapsamda sınırlı salt-okuma yetkili.", self.version, tool.risk)
