from typing import Annotated
from pydantic import Field
from nova.api.system_schemas import Strict
from nova.api.plan_schemas import Id,ImportedDefinitionView,SkillPrepare,InstructionDefinitionView

Name=Annotated[str,Field(pattern=r'^[^\x00-\x1f/\\:]{1,80}$')]
class ImportFile(Strict):
    text:Annotated[str,Field(min_length=1,max_length=6144)]
    source_name:Name
class ImportPreview(Strict):
    ticket:Id
    skill:ImportedDefinitionView
    source_sha256:Annotated[str,Field(pattern='^[a-f0-9]{64}$')]
    source_name:Name
    replaces_version:Annotated[str,Field(pattern=r'^[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}$')]|None
    ttl_seconds:Annotated[int,Field(ge=120,le=120)]
class InstructionImportPreview(ImportPreview):
    skill:InstructionDefinitionView
    instructions:Annotated[str,Field(min_length=1,max_length=1024)]
class AdmitImport(Strict):
    ticket:Id
    replace:bool
class ChangeImport(Strict):
    skill_id:Annotated[str,Field(pattern=r'^(?:imported\.[a-z][a-z0-9_]{0,23}(?:\.[a-z][a-z0-9_]{0,23})?|instruction\.[a-z][a-z0-9_]{0,31})$')]
    version:Annotated[str,Field(pattern=r'^[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}$')]
    manifest_sha256:Annotated[str,Field(pattern='^[a-f0-9]{64}$')]
    revision:Annotated[int,Field(ge=0,le=2**53-2)]
class EnableImport(ChangeImport):enabled:bool
