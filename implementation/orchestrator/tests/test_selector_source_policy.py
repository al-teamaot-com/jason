from dataclasses import replace
from datetime import datetime, timezone
import pytest
from orchestrator.resource_capability_catalog import endpoint_device_read
from orchestrator.dynamic_capability_catalog import _offer
from orchestrator.dynamic_conversation_kernel import ConversationEntity
from orchestrator.tests.test_open_world_selector_grounding import resource, BindingClient, context, OpenWorldGroundedSelectorResolver, GroundedConversationIntentBuilder, OpenWorldResourceCatalog

def test_projection():
    c=endpoint_device_read(datetime.now(timezone.utc))
    assert _offer(c).input_schema['selector_source_policy']=={'resource_id':'verified_canonical_only'}

@pytest.mark.parametrize('policy',[{'unknown':'verified_entity_only'},{'resource_id':'unknown'},'invalid'])
def test_invalid_policy(policy):
    c=endpoint_device_read(datetime.now(timezone.utc))
    with pytest.raises(ValueError,match='invalid selector source policy'):
        _offer(replace(c,metadata={**c.metadata,'selector_source_policy':policy}))

@pytest.mark.parametrize('reverse',[False,True])
def test_mixed(reverse):
    a=resource(resource_type='thing',collection_supported=False,selector_keys=('resource_id',))
    b=replace(a,capability_name='thing.strict.read',selector_source_policy=(('resource_id','verified_entity_only'),))
    client=BindingClient({'bindings':[{'argument':'resource_id','source_type':'literal','source_id':None,'literal':'NODE-77'}]})
    r=OpenWorldGroundedSelectorResolver(builder=GroundedConversationIntentBuilder(client=client))
    g=r.ground(human_text='Read NODE-77',context=context(),catalog=OpenWorldResourceCatalog(resources=(b,a) if reverse else (a,b)))
    assert a.resource_handle in g.selectors_by_handle
    assert b.resource_handle not in g.selectors_by_handle

@pytest.mark.parametrize('reverse',[False,True])
def test_canonical_policy_is_isolated_from_verified_display_policy(reverse):
    base=resource(resource_type='thing',collection_supported=False,selector_keys=('resource_id',))
    broad=replace(base,capability_name='thing.broad.read',selector_source_policy=(('resource_id','verified_entity_only'),))
    strict=replace(base,capability_name='thing.canonical.read',selector_source_policy=(('resource_id','verified_canonical_only'),))
    entity=ConversationEntity(ref='thing-1',kind='thing',canonical_id='durable-123',display_name='NODE-77',provenance='fixture')
    ctx=replace(context(),entities=(entity,),active_entity_refs={'thing':'thing-1'})
    client=BindingClient({'bindings':[{'argument':'resource_id','source_type':'entity','source_id':'thing-1:display_name','literal':None}]})
    resolver=OpenWorldGroundedSelectorResolver(builder=GroundedConversationIntentBuilder(client=client))
    grounded=resolver.ground(human_text='Read NODE-77',context=ctx,catalog=OpenWorldResourceCatalog(resources=(strict,broad) if reverse else (broad,strict)))
    assert grounded.selectors_by_handle[broad.resource_handle]=='NODE-77'
    assert strict.resource_handle not in grounded.selectors_by_handle
