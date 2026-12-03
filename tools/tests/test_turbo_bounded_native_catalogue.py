"""Shared, typed original Teams release catalog admits exactly one new action."""
from pathlib import Path
from copy import deepcopy
import pytest

from tools import owner_objective_maintenance_anchor as anchor
from tools import owner_objective_anchor_successor as successor
from tools import owner_objective_root_worker as root_worker
from tools import owner_objective_bounded_engineering_release as domain
from jason_runtime import native_approval_boundary as boundary


def test_current_source_catalogue_reuses_existing_approver_and_runtime():
    actions, names=successor.source_declarations(
        Path(anchor.__file__).read_bytes())
    expected=(domain.ACTION,domain.SCHEMA)
    declared=[row for row in actions
              if (row['action_id'],row['scope_schema_id'])==expected]
    assert len(declared)==1
    assert declared[0]['component_id']=='coordinated-release'
    assert declared[0]['capability_name']==domain.CONTRACT[0]
    assert declared[0]['capability_version']==domain.CONTRACT[1]
    assert len(names)<=64
    assert domain.IMPLEMENTATION in names
    assert all(name in names for name in domain.REVIEW_SOURCES)
    assert root_worker.PRODUCTION_ACTION_SCOPES[domain.ACTION]==domain.SCHEMA
    assert boundary.PRODUCTION_V2_SCOPES[domain.ACTION]==domain.SCHEMA
    selected=anchor.production_handler(*expected)
    assert selected==(domain,domain.review_activation,
                      domain.dispatch_activation_handoff)
    assert domain.ACTION not in boundary.PRODUCTION_SAME_SOURCE_ACTIONS


def argument_source():
    return {
        'component_id':'coordinated-release',
        'candidate_sha':'a'*40,
        'rollback_sha':'b'*40,
        'scope_sha256':'c'*64,
        'manifest_sha256':'c'*64,
        'action_id':domain.ACTION,
        'scope_schema_id':domain.SCHEMA,
    }


def test_original_shared_native_v2_argument_validator_accepts_exact_only():
    assert boundary.validate_reviewed_contract_arguments(
        boundary.PRODUCTION_V2,argument_source()) is None


@pytest.mark.parametrize('fault',[
    'same_revision','wrong_action','wrong_schema','extra_privileges',
    'cross_tenant','wrong_component','unbound_manifest','malformed_scope',
    'unregistered_legacy'
])
def test_original_native_admission_refuses_nonexact_actions(fault):
    args=argument_source()
    if fault=='same_revision':args['rollback_sha']=args['candidate_sha']
    elif fault=='wrong_action':args['action_id']='MAINTENANCE'
    elif fault=='wrong_schema':args['scope_schema_id']='admin-any-v1'
    elif fault=='extra_privileges':args['root_shell']=True
    elif fault=='cross_tenant':args['organization_id']='external'
    elif fault=='wrong_component':args['component_id']='approval-infrastructure'
    elif fault=='unbound_manifest':args['manifest_sha256']='f'*64
    elif fault=='malformed_scope':args['scope_sha256']='not-a-digest'
    elif fault=='unregistered_legacy':
        with pytest.raises(PermissionError):
            boundary.validate_reviewed_contract_arguments(
                boundary.CONTRACTS['coordinated-release'],args)
        return
    with pytest.raises(PermissionError):
        boundary.validate_reviewed_contract_arguments(
            boundary.PRODUCTION_V2,args)


def test_live_v1_source_shape_has_no_implicit_ability_to_select_new_action():
    # The v1 ABI carries five fields, not a registered native-v2 action.
    args=argument_source()
    assert len(args)==7
    assert boundary.CONTRACTS['coordinated-release']!=boundary.PRODUCTION_V2
    assert domain.ACTION not in root_worker.PRODUCTION_PUBLICATIONS
    assert domain.ACTION not in boundary.PRODUCTION_SAME_SOURCE_ACTIONS
