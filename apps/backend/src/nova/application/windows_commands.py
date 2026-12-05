"""Deterministik metadata → yeni typed action. Sınıflandırma izin değildir."""
from nova.application.text_processing import TextProcessingService
from nova.domain.routing import ToolRequest,Clarification,Unsupported
from nova.domain.tasks import ActionRequest,TaskError


def command_action(text: str,task_id: str,action_id: str,roots: tuple[str,...]) -> ActionRequest:
    _,decision,_=TextProcessingService().resolve(text,roots)
    if isinstance(decision,ToolRequest):
        from nova.domain.system_tools import SYSTEM_TOOLS
        scope=SYSTEM_TOOLS.get(decision.tool_id) or {'windows.open_app':'windows.apps','windows.search_files':'windows.files','windows.web_search':'windows.web'}[decision.tool_id]
        return ActionRequest(task_id,action_id,decision.tool_id,decision.arguments,scope)
    if isinstance(decision,Clarification) and decision.reason=='root_selection':
        raise TaskError('ROOT_SELECTION_REQUIRED','Dosya araması için tek bir izinli kök gerekli; erişim genişletilmedi.',403)
    if isinstance(decision,Unsupported) and decision.reason=='unsupported_target':
        raise TaskError('APP_NOT_ALLOWED','Uygulama desteklenen kayıtlar arasında değil.',403)
    raise TaskError('COMMAND_UNSUPPORTED','Bu metin açık, desteklenen tek bir Windows komutu değil. Hedefi netleştirin.',422)
