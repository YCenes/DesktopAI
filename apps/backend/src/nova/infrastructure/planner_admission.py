"""Reviewed backend-owned admission. No runtime file, env, UI or network input.

User approval: Trusted Live Planner Activation, 2026-12-03. This exact T01
evidence was reviewed against the five-case PASS report, not learned from a
model name. Original diagnostic evidence remains unapproved and immutable.
Replacing/renewing this record requires another explicit trusted review.
"""
import json
from nova.domain.planner_capability import authorizes,binding,digest

ADMISSION_ID='planner-targeted-T01-reviewed-20261203'
SOURCE_REPORT_SHA256='9fb874fc1533c55cc0ce333462f63115633a7ff13838041a5114902210134b81'
EVIDENCE_SHA256='c0fb7ce2d4f437c088e5d1089cbd17f291aa068c68ad74a51f9622fb5ab0d29b'
BINDING_SHA256='1a9b0db3e299195f010807f349cc83f3880ccefb886f33773c53e32b592dc5f0'
# Exact reviewed copy; no diagnostic directory is searched or loaded at runtime.
_EVIDENCE_JSON='''{
  "version":1,"status":"PASS",
  "binding":{
    "model_id":"mistral/mistral-small","provider_id":"mistral",
    "schema_sha256":"d0c06a09d4a82787af95750f1c55a377e38d0b4541b8ae245983f6a9e3bdd9f0",
    "instructions_sha256":"9474fc4a8d45ef4028c6ee14e5c8fc21a3e093ba7d13f23499acfea5be2fc7fe",
    "grounding_version":"turkish-grounding-2","max_output_tokens":768,
    "timeout_seconds":10,"input_upper_limit":6144,"context_limit":8192,
    "stream":false,"response_format":"json_schema","strict":true,
    "provider_only":["mistral"],"retries":0,"provider_fallback":false
  },
  "actual_model_identity":"mistral/mistral-small","actual_provider":null,
  "system_fingerprint_sha256":"aa71741a972eb19525b09e44a2be5fecdccae3d9e71335a315b56cbb205e4ef6",
  "upstream_alias_mutable":true,
  "verified_at_utc":"2026-12-03T16:07:01.783903+00:00",
  "expires_at_utc":"2026-12-04T16:07:01.783903+00:00",
  "evidence_sha256":"0b1e658412fe0f9ec86d2121d86031f201dffb7d04eb388f0e7a5de19c2e01fa",
  "approved_for_live":false
}'''


def admits(request,now):
    """Capability only: never consent, permission, spending or native dispatch."""
    try:
        record=json.loads(_EVIDENCE_JSON)
        if digest(record)!=EVIDENCE_SHA256 or digest(binding(request))!=BINDING_SHA256:return False
        # Review grants eligibility only to an in-memory copy. Original evidence,
        # its verification time and expiry are never rewritten or extended.
        record['approved_for_live']=True
        return authorizes(record,request,now)
    except (ValueError,TypeError,KeyError,AttributeError,RecursionError):
        return False
