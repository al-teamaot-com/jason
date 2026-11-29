"""Full card evidence remains exact and bounded through the real Teams renderer."""
import json
import pytest

from orchestrator.teams_conversation_flow import BoundConversationPrincipal, ConversationIntent, ConversationGuidanceRequiredError
from orchestrator.teams_request_factory import GovernedTeamsOrchestrationRequestFactory
from connectors.microsoft_graph.teams_approval_channel import render_approval_card
from jason_runtime.playbook_autonomy_review import TeamsGatewayPlaybookApprovalSender
from test_universal_plan_issuance import RegisteredCapabilities, identity, with_issuer
from test_universal_teams_approval_runtime import setup, NOW


def issue(tmp_path, arguments):
    env = setup(tmp_path)
    delivery, issuer = with_issuer(env)
    factory = GovernedTeamsOrchestrationRequestFactory(authority=issuer.authority,
        capabilities=RegisteredCapabilities(), approval_requester=env.handler,
        execution_id_factory=lambda: "rich-reviewed-execution", clock=lambda: NOW)
    return env, delivery, factory, ConversationIntent("synthetic.resource.read", arguments)


def submit(factory, intent):
    return factory.build(principal=BoundConversationPrincipal("requester-a", "org", "client"),
        intent=intent, identity=identity(), correlation_id="rich-reviewed-correlation")


@pytest.mark.parametrize("arguments", [
    {"resource_id": "exact-test", "selected_rows": [{"id": str(i), "scope": "selected"} for i in range(70)]},
    {"resource_id": "exact-test", "reviewed_labels": ["é" * 35 for _ in range(30)]},
])
def test_every_parameter_survives_chunking_and_actual_adaptive_card_render(tmp_path, arguments):
    env, delivery, factory, intent = issue(tmp_path, arguments)
    with pytest.raises(ConversationGuidanceRequiredError, match="universal_approval_requested"):
        submit(factory, intent)
    pending, = delivery.requests
    steps = [(label, value) for label, value in pending.presentation.facts if label.startswith("Step 1")]
    assert len(steps) > 1 and len(steps) <= 32
    prefix = "synthetic.resource.read@1.0 "
    assert steps[0][1].startswith(prefix)
    actual = steps[0][1][len(prefix):] + "".join(value for _, value in steps[1:])
    expected = json.dumps(arguments, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    assert actual == expected
    assert env.handler.requests.require(pending.approval_id).arguments == arguments
    card = TeamsGatewayPlaybookApprovalSender._adaptive_card(render_approval_card(pending))
    facts = next(item["facts"] for item in card["body"] if item["type"] == "FactSet")
    rendered = [(item["title"], item["value"]) for item in facts if item["title"].startswith("Step 1")]
    assert rendered == steps
    assert all(set(action["data"]) == {"approval_id", "decision", "card_challenge"} for action in card["actions"])
    assert not env.provider.calls


def test_aggregate_overflow_is_rejected_before_retention_delivery_or_execution(tmp_path):
    arguments = {"resource_id": "exact-test", "reviewed_labels": ["scope:" + "x" * 200 for _ in range(100)]}
    env, delivery, factory, intent = issue(tmp_path, arguments)
    with pytest.raises(ValueError, match="total card review bound"):
        submit(factory, intent)
    assert not delivery.requests and not env.provider.calls
    assert not env.handler.requests.contains("planapproval-issued")
    assert env.approvals.get("planapproval-issued") is None


def test_real_json_pair_card_preserves_every_bound_material_and_version_wide_meaning(tmp_path):
    from test_json_playbook_admin import environment, PLAYBOOK, VERSION
    env = environment(tmp_path)
    result = env.workflow.promote_and_activate(playbook_id=PLAYBOOK, version=VERSION)
    pending, = env.delivery.requests
    assert "permission covers this version's listed writes" in pending.presentation.summary
    assert "Root selection separately limits current targets" in pending.presentation.summary
    retained = env.handler.requests.steps(result["approval_id"])
    card = TeamsGatewayPlaybookApprovalSender._adaptive_card(render_approval_card(pending))
    facts = next(item["facts"] for item in card["body"] if item["type"] == "FactSet")
    for index, request in enumerate(retained, 1):
        rendered = [item["value"] for item in facts if item["title"].startswith(f"Step {index} part ")]
        assert rendered
        prefix = request.capability_name + "@" + request.capability_version + " "
        assert rendered[0].startswith(prefix)
        canonical = rendered[0][len(prefix):] + "".join(rendered[1:])
        assert json.loads(canonical) == dict(request.arguments)
    # This exact acceptance setup fits the actual adapter's normal small card.
    assert len(facts) <= 30 and len(json.dumps(card).encode()) < 19200
    assert not env.executor.calls and not env.promotions.list_all()
