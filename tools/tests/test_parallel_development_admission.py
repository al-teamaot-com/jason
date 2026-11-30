from tools.dependency_conflict_service import admission


def work(wid, *, state='active', kind='repair', **domains):
    data = {'id': wid, 'state': state, 'kind': kind}
    for key in ('files', 'components', 'contracts', 'providers', 'schemas',
                'deployment_paths', 'authorization_paths', 'tenant_scopes', 'depends_on'):
        data[key] = domains.get(key, [])
    return data


def test_parallel_independent_repair_is_admitted_despite_production_hold():
    assert admission(work('B', components=['kfs']), [work('A', components=['sharepoint'])])['state'] == 'admitted'


def test_shared_contract_conflict_blocks_admission():
    result = admission(work('B', contracts=['mcp-v1']), [work('A', contracts=['mcp-v1'])])
    assert result['state'] == 'blocked_by_dependency'
    assert result['conflicts'][0]['reasons'] == ['contracts']


def test_shared_governance_and_tenant_scope_conflicts():
    a = work('A', authorization_paths=['owner-gate'], tenant_scopes=['shared'])
    b = work('B', authorization_paths=['owner-gate'], tenant_scopes=['shared'])
    assert admission(b, [a])['state'] == 'blocked_by_dependency'


def test_explicit_dependencies_require_verified_upstream():
    b = work('B', components=['new'], depends_on=['A'])
    assert admission(b, [work('A', components=['old'])])['state'] == 'blocked_by_dependency'
    assert admission(b, [work('A', components=['old'], state='production_verified')])['state'] == 'admitted'


def test_missing_semantic_metadata_fails_closed():
    b = work('B', components=['independent'])
    del b['contracts']
    assert admission(b, [])['state'] == 'blocked'


def test_new_features_wait_for_real_production_health():
    b = work('B', kind='feature', components=['new'])
    assert admission(b, [])['state'] == 'blocked'
    assert admission(b, [], production_healthy=True)['state'] == 'admitted'


def test_unknown_and_duplicate_inventory_cannot_allow_new_work():
    b = work('B', components=['new'])
    assert admission(b, [work('A', components=['old'], state='unknown')])['state'] == 'blocked'
    a = work('A', components=['old'])
    assert admission(b, [a, a])['state'] == 'blocked'


def test_same_file_conflict_and_finished_work_not_active():
    b = work('B', files=['tools/worker.py'])
    a = work('A', files=['tools/worker.py'])
    assert admission(b, [a])['state'] == 'blocked_by_dependency'
    assert admission(b, [work('A', state='production_verified', files=['tools/worker.py'])])['state'] == 'admitted'


def test_cli_refuses_conflict_with_nonzero_status(tmp_path):
    import json
    import subprocess
    import sys
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    inv, candidate, out = [tmp_path / name for name in ('inventory.json', 'candidate.json', 'out.json')]
    inv.write_text(json.dumps({'items': [work('A', components=['core'])]}))
    candidate.write_text(json.dumps(work('B', components=['core'])))
    run = subprocess.run([sys.executable, str(root / 'tools/dependency_conflict_service.py'),
                          '--input', str(inv), '--candidate', str(candidate), '--output', str(out)],
                         capture_output=True, text=True, check=False)
    assert run.returncode == 2
    assert json.loads(out.read_text())['state'] == 'blocked_by_dependency'


def test_legacy_overlap_analysis_also_sees_shared_authorization_and_tenant_scope():
    from tools.dependency_conflict_service import analyze
    a = work('A', authorization_paths=['owner-approval'], tenant_scopes=['aot-shared'])
    b = work('B', authorization_paths=['owner-approval'], tenant_scopes=['aot-shared'])
    result = analyze([a, b])
    assert result['status'] == 'conflict'
    assert set(result['conflicts'][0]['reasons']) == {'authorization_paths', 'tenant_scopes'}


def test_legacy_overlap_normalizes_shared_scope_like_new_claim_admission():
    from tools.dependency_conflict_service import analyze
    older = work('DEV-OLD', contracts=['  SharePoint-Shared-API '],
                 depends_on=[' DEV-OTHER '])
    newer = work('DEV-OTHER', contracts=['sharepoint-shared-api'])
    assert admission(newer, [older])['state'] == 'blocked_by_dependency'
    result = analyze([older, newer])
    assert result['status'] == 'conflict'
    assert set(result['conflicts'][0]['reasons']) == {'contracts', 'dependency'}


def test_legacy_scope_comparison_refuses_malformed_nonstring_tokens():
    from tools.dependency_conflict_service import analyze
    import pytest
    older = work('DEV-A', contracts=['sharepoint-api'])
    older['contracts'] = [{'unreviewed': 'object'}]
    with pytest.raises(ValueError):
        analyze([older, work('DEV-B', contracts=['sharepoint-api'])])


def test_casefold_duplicate_existing_identity_is_not_a_new_claim():
    candidate = work('DEV-42', components=['independent-new-work'])
    existing = work('DEV-42', components=['other-component'])
    assert admission(candidate, [existing]) == {
        'state': 'blocked', 'reasons': ['invalid_existing_inventory']}
    case_variant = work('dev-42', components=['other-component'])
    assert admission(candidate, [case_variant]) == {
        'state': 'blocked', 'reasons': ['invalid_existing_inventory']}


def test_existing_case_variant_identifiers_are_not_independent_records():
    candidate = work('DEV-99', components=['unrelated-component'])
    old = work('DEV-42', components=['other-component'])
    duplicate = work('dev-42', components=['different-component'])
    assert admission(candidate, [old, duplicate]) == {
        'state': 'blocked', 'reasons': ['invalid_existing_inventory']}


def test_scope_registry_rejects_case_variant_workstream_identifiers(tmp_path):
    import json
    import pytest
    from tools.dependency_conflict_service import load_claim_scopes
    registry = tmp_path / 'registry.json'
    a = work('DEV-42', components=['component-a'])
    b = work('DEV-42', components=['component-b'])
    a.pop('id'); a.pop('state')
    b.pop('id'); b.pop('state')
    registry.write_text(json.dumps({'schema_version': '1.0',
                                    'workstreams': {'DEV-42': a, 'DEV-42X': b}}))
    assert set(load_claim_scopes(registry)) == {'DEV-42', 'DEV-42X'}
    registry.write_text(json.dumps({'schema_version': '1.0',
                                    'workstreams': {'DEV-X': a, 'DEV-x': b}}))
    with pytest.raises(ValueError):
        load_claim_scopes(registry)
