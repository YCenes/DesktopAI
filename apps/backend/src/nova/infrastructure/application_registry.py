"""Fixed native definitions; never resolve paths or arguments from user data."""
from dataclasses import dataclass
from pathlib import Path
from dataclasses import asdict
import hashlib
import json
from nova.domain.tasks import TaskError


@dataclass(frozen=True)
class NativeApplication:
    relative_image: tuple[str, ...]
    verification_policy: str = 'microsoft_production_root'
    launch_strategy: str = 'win32_no_args'
    allowed_arguments: tuple[str, ...] = ()
    root: str = 'windows'
    leaf_pins: tuple[str, ...] = ()
    installation_policy: str = 'windows_production'


NATIVE_APPLICATIONS = {
    'windows.notepad': NativeApplication(('System32', 'notepad.exe')),
    'windows.explorer': NativeApplication(('explorer.exe',)),
    'windows.edge': NativeApplication(('Microsoft','Edge','Application','msedge.exe'),
        verification_policy='reviewed_authenticode_leaf',root='program_files_x86',installation_policy='machine_edge_b',
        leaf_pins=('08aeef8a64ead0f1d29ab1586dd0a74451fc74c84de36dc7a060e8593e5ce2fc',)),
    'windows.vscode': NativeApplication(('Microsoft VS Code','Code.exe'),
        verification_policy='reviewed_authenticode_leaf',root='program_files',installation_policy='machine_vscode_a',
        leaf_pins=('d33927e4dda9b91def9f8ed282549a49217ed8cacf54577a690963cbc5eff3ed',)),
}


def policy_manifest_version():
    return hashlib.sha256(('practical-bc-v1|'+json.dumps({k:asdict(v) for k,v in NATIVE_APPLICATIONS.items()},sort_keys=True)).encode()).hexdigest()


def installation_definition(app_id, installation_kind=None):
    from dataclasses import replace
    definition=NATIVE_APPLICATIONS.get(app_id)
    if definition is None:raise TaskError('APP_NOT_ALLOWED','Uygulama kayıtlı değil.',403)
    if installation_kind=='user':
        if app_id!='windows.vscode':raise TaskError('APP_INSTALLATION_UNSUPPORTED','Bu uygulama için kullanıcı kurulumu desteklenmiyor.',403)
        return replace(definition,root='local_app_data',relative_image=('Programs','Microsoft VS Code','Code.exe'),installation_policy='user_vscode_c')
    if installation_kind not in (None,'machine'):raise TaskError('APP_INSTALLATION_UNSUPPORTED','Kurulum türü desteklenmiyor.',403)
    return definition


def application_image(native, app_id, installation_kind=None) -> Path:
    definition = installation_definition(app_id,installation_kind)
    if definition.root=='windows':
        return native.windows_directory().joinpath(*definition.relative_image)
    image=native.known_folder(definition.root).joinpath(*definition.relative_image)
    if not image.is_file():
        if app_id=='windows.vscode' and (native.known_folder('local_app_data')/'Programs/Microsoft VS Code/Code.exe').is_file():
            raise TaskError('APP_INSTALLATION_UNSUPPORTED','Makine VS Code kurulumu bulunamadı. Desteklenen kullanıcı kurulumu için izin yöneticisinde kurulum türünü açıkça seçip riskleri inceleyin; otomatik geçiş yapılmaz.',403)
        raise TaskError('APP_NOT_INSTALLED','Seçilen sabit kurulum bulunamadı. Farklı konum veya ZIP executable seçilmez.',403)
    return image
