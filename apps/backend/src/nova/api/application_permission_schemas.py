from typing import Annotated, Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator, StrictBool


class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid',strict=True)


Revision = Annotated[int,Field(ge=0,le=2**53-2)]
ReceiptId = Annotated[str,Field(pattern=r'^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$')]


class VerifyApp(Strict):
    app_id: Literal['windows.notepad','windows.explorer','windows.edge','windows.vscode']


class VerifyInstallation(VerifyApp):
    installation_kind: Literal['machine','user'] | None = None


class GrantApp(VerifyApp):
    receipt_id: ReceiptId
    revision: Revision
    risk_acknowledged: StrictBool = False


class RevokeApp(VerifyApp):
    revision: Revision


class IdentityView(Strict):
    path: Annotated[str,Field(min_length=1,max_length=240)]
    sha256: Annotated[str,Field(pattern='^[a-f0-9]{64}$')]
    identity: Annotated[str,Field(pattern='^[a-f0-9]{64}$')]
    publisher: Literal['Microsoft Corporation']


class InstallationIdentityView(Strict):
    path: Annotated[str,Field(min_length=1,max_length=240)]
    sha256: Annotated[str,Field(pattern='^[a-f0-9]{64}$')]
    identity: Annotated[str,Field(pattern='^[a-f0-9]{64}$')]
    publisher: Literal['Microsoft Corporation']
    installation_kind: Literal['machine','user']
    trust_policy: Literal['machine_edge_b','machine_vscode_a','user_vscode_c']
    policy_version: Annotated[str,Field(pattern='^[a-f0-9]{64}$')]
    signer_sha256: Annotated[str,Field(pattern='^[a-f0-9]{64}$')]
    user_sid: Annotated[str,Field(max_length=184)] | None
    risk_acknowledged: bool


class AppPermissionView(Strict):
    app_id: Literal['windows.notepad','windows.explorer','windows.edge','windows.vscode']
    name: Literal['Not Defteri','Dosya Gezgini','Microsoft Edge','Visual Studio Code']
    source: Literal['managed','temporary_external']
    read_only: bool
    source_path: Annotated[str,Field(min_length=1,max_length=512)]
    revision: Revision
    enabled: bool
    stored_sha256: Annotated[str,Field(pattern='^[a-f0-9]{64}$')] | None
    identity_status: Literal['not_checked','verified','changed','unavailable']
    verification: IdentityView | InstallationIdentityView | None
    error_code: Annotated[str,Field(min_length=1,max_length=64)] | None
    task_approval_required: Literal[True]

    @model_validator(mode='after')
    def canonical_name(self):
        from nova.domain.application_aliases import APPLICATIONS
        if self.name != APPLICATIONS[self.app_id].canonical_name:
            raise ValueError('Application identity mismatch')
        from nova.domain.application_identity import identity_for_app
        if self.verification and not identity_for_app(self.verification.model_dump(),self.app_id):raise ValueError('Installation identity mismatch')
        return self


class VerifiedAppView(Strict):
    state: AppPermissionView
    receipt_id: ReceiptId
    revision: Revision


class AppPermissionList(Strict):
    applications: Annotated[list[AppPermissionView],Field(min_length=4,max_length=4)]

    @model_validator(mode='after')
    def unique_apps(self):
        if [app.app_id for app in self.applications] != ['windows.notepad','windows.explorer','windows.edge','windows.vscode'] or len({app.revision for app in self.applications}) != 1:
            raise ValueError('Application list mismatch')
        return self
