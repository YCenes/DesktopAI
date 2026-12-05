"""Strict presentation/persistence identity validation, no OS dependencies."""
import re

BASE_FIELDS={'path','sha256','identity','publisher'}
INSTALL_FIELDS={'installation_kind','trust_policy','policy_version','signer_sha256','user_sid','risk_acknowledged'}


def valid_identity(value):
    if not isinstance(value,dict) or set(value) not in (BASE_FIELDS,BASE_FIELDS|INSTALL_FIELDS):return False
    if any(not isinstance(value.get(k),str) for k in BASE_FIELDS):return False
    if not 1<=len(value['path'])<=240 or value['publisher']!='Microsoft Corporation':return False
    if not all(re.fullmatch('[a-f0-9]{64}',value[k]) for k in ('sha256','identity')):return False
    if set(value)==BASE_FIELDS:return True
    if value['installation_kind'] not in ('machine','user') or type(value['risk_acknowledged']) is not bool:return False
    if not all(isinstance(value[k],str) and re.fullmatch('[a-f0-9]{64}',value[k]) for k in ('policy_version','signer_sha256')):return False
    if value['installation_kind']=='user':
        return value['trust_policy']=='user_vscode_c' and isinstance(value['user_sid'],str) and re.fullmatch(r'S-1-5-21-(?:\d+-){3}\d+',value['user_sid']) is not None and len(value['user_sid'])<=184
    return value['trust_policy'] in ('machine_edge_b','machine_vscode_a') and value['user_sid'] is None and value['risk_acknowledged'] is False


def identity_for_app(value,app_id):
    if not valid_identity(value):return False
    policy=value.get('trust_policy')
    if app_id=='windows.edge':return policy=='machine_edge_b'
    if app_id=='windows.vscode':return policy in ('machine_vscode_a','user_vscode_c')
    return set(value)==BASE_FIELDS
