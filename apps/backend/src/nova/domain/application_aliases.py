"""Kayıtlı uygulamalar için açık dil alias'ları; executable/path çözümlemez."""
from dataclasses import dataclass
from typing import Literal
from nova.domain.text import matching_text, normalize_text

ApplicationId = Literal['windows.notepad', 'windows.explorer', 'windows.edge', 'windows.vscode']


@dataclass(frozen=True)
class ApplicationAlias:
    app_id: str
    canonical_name: str
    aliases: frozenset[str]


REGISTERED_APPLICATIONS = (
    ApplicationAlias('windows.notepad', 'Not Defteri', frozenset({
        'not defteri', 'not defterini', "not defteri'ni",
        'notepad', 'notepadi', 'notepadı', "notepad'i", "notepad'ı",
    })),
    ApplicationAlias('windows.explorer', 'Dosya Gezgini', frozenset({
        'dosya gezgini', 'dosya gezginini', "dosya gezgini'ni",
        'windows gezgini', 'windows gezginini', "windows gezgini'ni",
        'file explorer', 'explorer', "explorer'ı", "explorer'i",
    })),
    ApplicationAlias('windows.edge', 'Microsoft Edge', frozenset({
        'edge', 'edgei', "edge'i", 'microsoft edge', 'microsoft edgei', "microsoft edge'i",
    })),
    ApplicationAlias('windows.vscode', 'Visual Studio Code', frozenset({
        'vs code', "vs code'u", 'vs codeu', 'vscode', "vscode'u", 'visual studio code',
        "visual studio code'u", 'visual studio codeu',
    })),
)

APPLICATIONS = {app.app_id: app for app in REGISTERED_APPLICATIONS}
assert len({alias for app in REGISTERED_APPLICATIONS for alias in app.aliases}) == sum(len(app.aliases) for app in REGISTERED_APPLICATIONS)


def registered_application(text: str) -> ApplicationAlias | None:
    key = matching_text(normalize_text(text)).replace('’', "'")
    return next((app for app in REGISTERED_APPLICATIONS if key in app.aliases), None)
