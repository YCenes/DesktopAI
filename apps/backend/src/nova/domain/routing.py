"""Framework-free routing data. A proposal never grants execution authority."""
from dataclasses import dataclass, asdict
from typing import Literal
from nova.domain.tasks import RegisteredAppArguments, ScopedSearchArguments, WebSearchArguments
from nova.domain.system_tools import EmptyArguments,DiskArguments,VolumeArguments,MuteArguments,SystemTool


@dataclass(frozen=True, kw_only=True)
class Decision:
    source: Literal['rule','model'] = 'rule'
    schema_version: Literal[1] = 1


@dataclass(frozen=True, kw_only=True)
class LocalAnswer(Decision):
    intent: Literal['greeting','arithmetic']
    kind: Literal['local_answer'] = 'local_answer'


@dataclass(frozen=True, kw_only=True)
class Conversation(Decision):
    kind: Literal['conversation'] = 'conversation'

@dataclass(frozen=True, kw_only=True)
class McpRequest(Decision):
    tool_id: Literal['mcp.github.list_issues','mcp.github.list_pull_requests','mcp.can_help.get_topic','mcp.can_help.search_topics']
    parameters: dict
    kind: Literal['mcp_request'] = 'mcp_request'

@dataclass(frozen=True, kw_only=True)
class FilesystemRequest(Decision):
    operation:str
    target:str
    name:str|None
    destination:str|None
    kind:Literal['filesystem_request']='filesystem_request'


@dataclass(frozen=True, kw_only=True)
class PlanProposal(Decision):
    template: Literal['system_overview','performance_assessment','memory_condition','power_audio_snapshot']
    drive: str | None
    threshold: int | None
    kind: Literal['plan_proposal'] = 'plan_proposal'


@dataclass(frozen=True, kw_only=True)
class ToolRequest(Decision):
    tool_id: Literal['windows.open_app','windows.search_files','windows.web_search'] | SystemTool
    arguments: RegisteredAppArguments | ScopedSearchArguments | WebSearchArguments | EmptyArguments | DiskArguments | VolumeArguments | MuteArguments
    kind: Literal['tool_request'] = 'tool_request'


@dataclass(frozen=True, kw_only=True)
class Clarification(Decision):
    reason: Literal['missing_argument','ambiguous_target','root_selection','multiple_intents','unresolved_reference','mcp_repository_missing','mcp_repository_ambiguous','mcp_repository_denied','mcp_arguments','mcp_configuration']
    missing_fields: tuple[Literal['app','query','root','request'], ...]
    kind: Literal['clarification'] = 'clarification'


@dataclass(frozen=True, kw_only=True)
class Unsupported(Decision):
    reason: Literal['unsupported_target','unsupported_capability']
    kind: Literal['unsupported'] = 'unsupported'


RoutingDecision = LocalAnswer | Conversation | ToolRequest | Clarification | Unsupported | PlanProposal | McpRequest | FilesystemRequest


def public(decision):
    result=asdict(decision)
    if 'missing_fields' in result:result['missing_fields']=list(result['missing_fields'])
    return result


def explanation(decision):
    if isinstance(decision,FilesystemRequest):return 'Yerel dosya isteği anlaşıldı. Kök ve seçimi doğrulayıp önizleyin; açık gönderim ve değişikliklerde ayrıca ekran onayı gerekir. Henüz dosya işlemi yapılmadı; bulut çağrısı yoktur.'
    if isinstance(decision,McpRequest):return 'Salt okunur bağlantı isteği anlaşıldı. Bağlantı ve izin durumunu kontrol edip önizlemeyi hazırlayın; ayrıca açıkça göndermeden araç çalışmaz. Bulut model çağrısı yapılmadı.'
    if isinstance(decision,PlanProposal):return 'Salt okunur plan önerisi hazır. Henüz ölçüm yapılmadı; ana pencerede planı inceleyip açıkça başlatın.'
    if isinstance(decision,ToolRequest):
        from nova.domain.system_tools import SYSTEM_TOOLS,MUTATIONS
        if decision.tool_id in SYSTEM_TOOLS:
            return 'Sistem ses isteği hazır. Oturum izni, açık görev gönderimi ve ayrıca ekran onayı gerekir; henüz işlem yapılmadı.' if decision.tool_id in MUTATIONS else 'Yerel bilgi isteği hazır. Henüz ölçüm yapılmadı; ana pencerede Bilgiyi getir ile açıkça gönderin. Oturum izni gerekir.'
    if isinstance(decision,ToolRequest):return 'Görev önerisi hazır. Henüz işlem yapılmadı; ana pencerede ayrıca görev oluşturun ve gereken ekran onayını verin.'
    if isinstance(decision,Unsupported):return 'Bu hedef veya işlem desteklenmiyor. Farklı bir uygulama seçmedim; görev oluşturulmadı.'
    if isinstance(decision,Clarification):
        return {
            'mcp_repository_missing':'Repository owner/repo adını veya izinli listedeki kesin repository adını belirtin. Otomatik hedef seçilmedi.',
            'mcp_repository_ambiguous':'Bu repository adı birden fazla izinli hedefe uyuyor. Tam owner/repo adını belirtin.',
            'mcp_repository_denied':'Bu repository izinli bağlantı listesinde yok. Ayarlar → Bağlantılar bölümündeki repository seçimini kontrol edin; erişim genişletilmedi.',
            'mcp_arguments':'Tek bir desteklenen istek belirtin: repository, açık/kapalı durumu ve gerekirse ilk 1–10 sonuç. Yerel destek için bellek, depolama veya pil konusunu belirtin.',
            'mcp_configuration':'Bağlantı yapılandırması güvenli biçimde okunamadı. Ayarlar → Bağlantılar bölümünü kontrol edin; ağ isteği yapılmadı.',
            'missing_argument':'Hangi hedefi veya arama ifadesini istiyorsunuz? Tam isteği yeniden yazın.',
            'ambiguous_target':'Hedef belirsiz. Tam uygulama veya dosya arama adını belirtin; tahmin etmeyeceğim.',
            'root_selection':'Dosya araması için tek bir izinli kök gerekli. Kök yapılandırmasını kontrol edin; erişim genişletilmedi.',
            'multiple_intents':'Birden fazla veya alternatif işlem var. Lütfen tek bir isteği açıkça belirtin.',
            'unresolved_reference':'“Onu” veya “bunu” hangi hedef için söylediniz? Hedefi açık adıyla yeniden belirtin.',
        }[decision.reason]
    return 'Bu ifadeyi bir çalıştırma talimatı olarak almıyorum; görev oluşturulmadı.'
