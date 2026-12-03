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


def test_real_selection_profile_survives_shared_native_card_and_both_renderers(tmp_path, monkeypatch):
    """Original exact selection impact reaches the real issued native card."""
    from dataclasses import replace
    from hashlib import sha256
    from autonomous_remediation.autonomous_principal import AutonomousPrincipal
    from test_shared_native_approval_boundary import native_env
    from tools.owner_objective_json_policy import build_selection_plan, profile
    from pathlib import Path
    # Runtime-only collection does not add the shared tool fixtures directory.
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "tools/tests"))
    from tools.tests.test_owner_objective_json_policy import selection_args

    selection_plan = build_selection_plan(**selection_args())
    reviewed = profile(selection_plan)
    env, root, ordinary, request, issuer, _ = native_env(tmp_path)
    # The disposable Root native contract exercises the existing issuer route;
    # the real fixed Root profile/contract has its independent signed tests.
    arguments = {**dict(reviewed.steps[0]["arguments"]),
                 "native_profile_sha256": request.arguments["native_profile_sha256"]}
    request = replace(request, arguments=arguments)
    policy = json.loads(env.policy.read_text())
    allowed = policy["organizations"]["org"]["request_allowlist"]
    allowed[0]["arguments_sha256"] = sha256(json.dumps(arguments,
        sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()
    env.policy.write_text(json.dumps(policy))
    captured = []
    original_stage = root.stage

    def stage(**kwargs):
        captured.append(kwargs["pending"])
        return original_stage(**kwargs)

    root.stage = stage
    result = issuer.submit_service_plan(requests=(request,),
        principal=AutonomousPrincipal("worker", "org"), title=reviewed.title,
        summary=reviewed.impact, production=True, ttl_seconds=900)
    pending, = captured
    assert result["approval_id"] in root.delivered and not ordinary.requests
    assert pending.presentation.summary == reviewed.impact
    card = TeamsGatewayPlaybookApprovalSender._adaptive_card(render_approval_card(pending))
    blocks = [item["text"] for item in card["body"] if item["type"] == "TextBlock"]
    assert reviewed.impact in blocks
    # The Root profile renderer emits the full original exact before/after
    # review text, not a digest substituted for target identity.
    for value in (reviewed.impact,):
        assert any(value == block for block in blocks)
    rendered = json.dumps(card, ensure_ascii=False)
    assert "target" in reviewed.impact.lower() and "hold" in reviewed.impact.lower()
    for entry in json.loads(selection_plan.files[0].after)["entries"]:
        for key in ("client_id", "target_id", "playbook_id", "version", "fingerprint"):
            assert entry[key] in reviewed.impact
            assert entry[key] in rendered
    assert "enabled" in reviewed.impact.lower()
    assert not env.provider.calls and not root.admitted
