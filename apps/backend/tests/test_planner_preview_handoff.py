"""Authenticated fake-provider API/SQLite/graph: existing v2 draft readback."""
from planner_contract_fixture import fixture


def test_llm_draft_survives_legacy_prepare_rejection_and_read_only_preview():
    data=fixture() # internally asserts exactly one fake inference, no dispatch until submit
    draft=data['ready']['plan']
    assert data['preview']==draft and draft['status']=='draft'
    assert draft['spec']['schema_version']==2 and draft['spec']['provenance']['source']=='llm'
    assert all(s['child'] is None for s in draft['steps'])
    assert data['preview_listing']['plans'][0]['plan_id']==draft['spec']['plan_id']
    assert data['completed']['spec']==draft['spec']
    assert data['completed']['status']=='completed' and len(data['history']['tasks'])==2
