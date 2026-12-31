from __future__ import annotations

from datetime import datetime

from kernel.capabilities import (
    CapabilityApproval,
    CapabilityDefinition,
    CapabilityEvidence,
    CapabilityLifecycle,
    CapabilityRegistryService,
    CapabilityRisk,
    CapabilityStewardship,
    IdempotencyBehavior,
)
from kernel.execution_providers import (
    ExecutionProvider,
    ExecutionProviderRegistryService,
    ProviderApproval,
    ProviderFeatures,
    ProviderHealth,
    ProviderLifecycle,
    ProviderLimits,
    ProviderStewardship,
    ProviderType,
)


IT_GLUE_PROVIDER = "it_glue"
AUTOTASK_PROVIDER = "autotask"
MICROSOFT_GRAPH_PROVIDER = "microsoft_graph"

DOCUMENTATION_ORGANIZATION_SEARCH = "documentation.organization.search"
DOCUMENTATION_ORGANIZATION_READ = "documentation.organization.read"
DOCUMENTATION_CONTACT_SEARCH = "documentation.contact.search"
DOCUMENTATION_CONTACT_READ = "documentation.contact.read"
DOCUMENTATION_LOCATION_SEARCH = "documentation.location.search"
DOCUMENTATION_LOCATION_READ = "documentation.location.read"
DOCUMENTATION_CONFIGURATION_SEARCH = "documentation.configuration.search"
DOCUMENTATION_CONFIGURATION_READ = "documentation.configuration.read"
DOCUMENTATION_DOCUMENT_SEARCH = "documentation.document.search"
DOCUMENTATION_DOCUMENT_READ = "documentation.document.read"
DOCUMENTATION_ATTACHMENT_SEARCH = "documentation.attachment.search"
DOCUMENTATION_ATTACHMENT_READ = "documentation.attachment.read"
DOCUMENTATION_ATTACHMENT_CONTENT_READ = "documentation.attachment.content.read"
DOCUMENTATION_FLEXIBLE_ASSET_SEARCH = "documentation.flexible.asset.search"
DOCUMENTATION_FLEXIBLE_ASSET_READ = "documentation.flexible.asset.read"
DOCUMENTATION_FLEXIBLE_ASSET_TYPE_SEARCH = "documentation.flexible.asset.type.search"
DOCUMENTATION_FLEXIBLE_ASSET_TYPE_READ = "documentation.flexible.asset.type.read"

SERVICE_COMPANY_SEARCH = "service.company.search"
SERVICE_COMPANY_READ = "service.company.read"
SERVICE_CONTACT_SEARCH = "service.contact.search"
SERVICE_CONTACT_READ = "service.contact.read"
SERVICE_RESOURCE_SEARCH = "service.resource.search"
SERVICE_RESOURCE_READ = "service.resource.read"
SERVICE_TICKET_SEARCH = "service.ticket.search"
SERVICE_TICKET_COUNT = "service.ticket.count"
SERVICE_TICKET_READ = "service.ticket.read"
SERVICE_TICKET_NOTES_SEARCH = "service.ticket.notes.search"
SERVICE_TICKET_TIME_ENTRY_SEARCH = "service.ticket.time.entry.search"
SERVICE_TICKET_ATTACHMENT_SEARCH = "service.ticket.attachment.search"
SERVICE_TICKET_ATTACHMENT_READ = "service.ticket.attachment.read"
SERVICE_TICKET_ATTACHMENT_CONTENT_READ = "service.ticket.attachment.content.read"
SERVICE_CONFIGURATION_SEARCH = "service.configuration.search"
SERVICE_CONFIGURATION_READ = "service.configuration.read"
SERVICE_CONTRACT_SEARCH = "service.contract.search"
SERVICE_CONTRACT_READ = "service.contract.read"
SERVICE_ENTITY_SEARCH = "service.entity.search"
SERVICE_ENTITY_READ = "service.entity.read"
SERVICE_ENTITY_DESCRIBE = "service.entity.describe"
SERVICE_ENTITY_FIELDS_DESCRIBE = "service.entity.fields.describe"
SERVICE_ENTITY_UDF_FIELDS_DESCRIBE = "service.entity.udf.fields.describe"
SERVICE_NOTIFICATION_HISTORY_SEARCH = "service.notification.history.search"
SERVICE_PRODUCT_SEARCH = "service.product.search"
SERVICE_PRODUCT_READ = "service.product.read"
SERVICE_PRODUCT_VENDOR_SEARCH = "service.product.vendor.search"
SERVICE_INVENTORY_ITEM_SEARCH = "service.inventory.item.search"
SERVICE_SERVICE_SEARCH = "service.service.search"
SERVICE_SERVICE_READ = "service.service.read"
SERVICE_SERVICE_BUNDLE_SEARCH = "service.service.bundle.search"
SERVICE_SERVICE_BUNDLE_READ = "service.service.bundle.read"
SERVICE_PURCHASE_ORDER_SEARCH = "service.purchase.order.search"
SERVICE_PURCHASE_ORDER_READ = "service.purchase.order.read"
SERVICE_PURCHASE_ORDER_ITEM_SEARCH = "service.purchase.order.item.search"
SERVICE_TICKET_CHARGE_SEARCH = "service.ticket.charge.search"
SERVICE_TICKET_CHARGE_READ = "service.ticket.charge.read"
SERVICE_INVOICE_SEARCH = "service.invoice.search"
SERVICE_INVOICE_READ = "service.invoice.read"
SERVICE_BILLING_ITEM_SEARCH = "service.billing.item.search"
SERVICE_BILLING_ITEM_READ = "service.billing.item.read"
SERVICE_QUOTE_SEARCH = "service.quote.search"
SERVICE_QUOTE_READ = "service.quote.read"
SERVICE_OPPORTUNITY_SEARCH = "service.opportunity.search"
SERVICE_OPPORTUNITY_READ = "service.opportunity.read"

IDENTITY_USER_SEARCH = "identity.user.search"
IDENTITY_USER_READ = "identity.user.read"
IDENTITY_AUTHENTICATION_METHODS_READ = "identity.authentication.methods.read"
IDENTITY_CONDITIONAL_ACCESS_SEARCH = "identity.conditional.access.search"
IDENTITY_DIRECTORY_ROLE_SEARCH = "identity.directory.role.search"
IDENTITY_DIRECTORY_ROLE_MEMBERS_SEARCH = "identity.directory.role.members.search"
COMMUNICATION_MAIL_MESSAGE_SEARCH = "communication.mail.message.search"
COMMUNICATION_MAIL_MESSAGE_READ = "communication.mail.message.read"
COMMUNICATION_MAIL_ATTACHMENT_SEARCH = "communication.mail.attachment.search"
COMMUNICATION_MAIL_ATTACHMENT_HASH_READ = "communication.mail.attachment.hash.read"
COMMUNICATION_MAIL_ATTACHMENT_DOCUMENT_FACTS_READ = "communication.mail.attachment.document.facts.read"


IT_GLUE_CAPABILITIES = frozenset(
    {
        DOCUMENTATION_ORGANIZATION_SEARCH,
        DOCUMENTATION_ORGANIZATION_READ,
        DOCUMENTATION_CONTACT_SEARCH,
        DOCUMENTATION_CONTACT_READ,
        DOCUMENTATION_LOCATION_SEARCH,
        DOCUMENTATION_LOCATION_READ,
        DOCUMENTATION_CONFIGURATION_SEARCH,
        DOCUMENTATION_CONFIGURATION_READ,
        DOCUMENTATION_DOCUMENT_SEARCH,
        DOCUMENTATION_DOCUMENT_READ,
        DOCUMENTATION_ATTACHMENT_SEARCH,
        DOCUMENTATION_ATTACHMENT_READ,
        DOCUMENTATION_ATTACHMENT_CONTENT_READ,
        DOCUMENTATION_FLEXIBLE_ASSET_SEARCH,
        DOCUMENTATION_FLEXIBLE_ASSET_READ,
        DOCUMENTATION_FLEXIBLE_ASSET_TYPE_SEARCH,
        DOCUMENTATION_FLEXIBLE_ASSET_TYPE_READ,
    }
)

AUTOTASK_CAPABILITIES = frozenset(
    {
        SERVICE_COMPANY_SEARCH,
        SERVICE_COMPANY_READ,
        SERVICE_CONTACT_SEARCH,
        SERVICE_CONTACT_READ,
        SERVICE_RESOURCE_SEARCH,
        SERVICE_RESOURCE_READ,
        SERVICE_TICKET_SEARCH,
        SERVICE_TICKET_COUNT,
        SERVICE_TICKET_READ,
        SERVICE_TICKET_NOTES_SEARCH,
        SERVICE_TICKET_TIME_ENTRY_SEARCH,
        SERVICE_TICKET_ATTACHMENT_SEARCH,
        SERVICE_TICKET_ATTACHMENT_READ,
        SERVICE_TICKET_ATTACHMENT_CONTENT_READ,
        SERVICE_CONFIGURATION_SEARCH,
        SERVICE_CONFIGURATION_READ,
        SERVICE_CONTRACT_SEARCH,
        SERVICE_CONTRACT_READ,
        SERVICE_ENTITY_SEARCH,
        SERVICE_ENTITY_READ,
        SERVICE_ENTITY_DESCRIBE,
        SERVICE_ENTITY_FIELDS_DESCRIBE,
        SERVICE_ENTITY_UDF_FIELDS_DESCRIBE,
        SERVICE_NOTIFICATION_HISTORY_SEARCH,
        SERVICE_PRODUCT_SEARCH,
        SERVICE_PRODUCT_READ,
        SERVICE_PRODUCT_VENDOR_SEARCH,
        SERVICE_INVENTORY_ITEM_SEARCH,
        SERVICE_SERVICE_SEARCH,
        SERVICE_SERVICE_READ,
        SERVICE_SERVICE_BUNDLE_SEARCH,
        SERVICE_SERVICE_BUNDLE_READ,
        SERVICE_PURCHASE_ORDER_SEARCH,
        SERVICE_PURCHASE_ORDER_READ,
        SERVICE_PURCHASE_ORDER_ITEM_SEARCH,
        SERVICE_TICKET_CHARGE_SEARCH,
        SERVICE_TICKET_CHARGE_READ,
        SERVICE_INVOICE_SEARCH,
        SERVICE_INVOICE_READ,
        SERVICE_BILLING_ITEM_SEARCH,
        SERVICE_BILLING_ITEM_READ,
        SERVICE_QUOTE_SEARCH,
        SERVICE_QUOTE_READ,
        SERVICE_OPPORTUNITY_SEARCH,
        SERVICE_OPPORTUNITY_READ,
        }
)

MICROSOFT_GRAPH_DIRECTORY_CAPABILITIES = frozenset(
    {
        IDENTITY_USER_SEARCH,
        IDENTITY_USER_READ,
        IDENTITY_AUTHENTICATION_METHODS_READ,
        IDENTITY_CONDITIONAL_ACCESS_SEARCH,
        IDENTITY_DIRECTORY_ROLE_SEARCH,
        IDENTITY_DIRECTORY_ROLE_MEMBERS_SEARCH,
    }
)

MICROSOFT_GRAPH_MAIL_CAPABILITIES = frozenset(
    {
        COMMUNICATION_MAIL_MESSAGE_SEARCH,
        COMMUNICATION_MAIL_MESSAGE_READ,
        COMMUNICATION_MAIL_ATTACHMENT_SEARCH,
        COMMUNICATION_MAIL_ATTACHMENT_HASH_READ,
        COMMUNICATION_MAIL_ATTACHMENT_DOCUMENT_FACTS_READ,
    }
)

MICROSOFT_GRAPH_CAPABILITIES = (
    MICROSOFT_GRAPH_DIRECTORY_CAPABILITIES | MICROSOFT_GRAPH_MAIL_CAPABILITIES
)


def _read_capability(
    *,
    now: datetime,
    capability_name: str,
    display_name: str,
    business_purpose: str,
    resource_types: str,
    operation: str,
    selector_keys: str,
    fact_hints: str,
    authoritative_change_sources: tuple[str, ...],
    collection_fact: str = "",
    canonical_facts: str = "",
    client_isolation_required: bool = False,
    resource_schema: dict | None = None,
    query_filter_bindings: dict | None = None,
    field_descriptions: dict | None = None,
    named_lookup_aliases: dict | None = None,
) -> CapabilityDefinition:
    """Build a provider-neutral, read-only capability awaiting live acceptance.

    These capabilities intentionally enter the registry as PILOT rather than ACTIVE.
    MCP capability discovery only publishes ACTIVE reads, so source composition can be
    tested without advertising a provider path before provider-backed acceptance proof.
    """

    metadata = {
        "provider_neutral": "true",
        "read_only": "true",
        "resource_types": resource_types,
        "operation": operation,
        "selector_keys": selector_keys,
        "fact_hints": fact_hints,
        "inquiry_hints": fact_hints,
        "planning_guidance": (
            "Use this governed read capability for the declared resource family. "
            "Human labels are selectors; durable resource identifiers are required "
            "for exact reads. Preserve ambiguity and never select the first match."
        ),
    }
    if collection_fact:
        metadata["collection_fact"] = collection_fact
    if named_lookup_aliases:
        metadata["named_lookup_aliases"] = named_lookup_aliases
    if canonical_facts:
        metadata["canonical_facts"] = canonical_facts
    if resource_schema:
        metadata["resource_schema"] = resource_schema
    if query_filter_bindings:
        metadata["query_filter_bindings"] = query_filter_bindings
    if field_descriptions:
        metadata["field_descriptions"] = field_descriptions

    return CapabilityDefinition(
        capability_name=capability_name,
        version="1.0",
        display_name=display_name,
        lifecycle_status=CapabilityLifecycle.PILOT,
        business_purpose=business_purpose,
        owner_service="Jason Resource Intelligence",
        architectural_capability_ids=frozenset({"JAC-005", "JAC-013"}),
        risk_level=CapabilityRisk.LOW,
        data_classifications=frozenset({"internal"}),
        permitted_execution_modes=frozenset({"deterministic"}),
        input_schema_reference=(
            f"schema://jason/{capability_name.replace('.', '-')}/1.0"
        ),
        output_schema_reference=(
            f"schema://jason/{capability_name.replace('.', '-')}-result/1.0"
        ),
        invoking_roles=frozenset({"orchestrator"}),
        approval=CapabilityApproval(required=False),
        evidence=CapabilityEvidence(
            required=True,
            requirements=("provider result", "source provider identity"),
            verification_requirements=(
                "resource selector remains in authorized organization scope",
                "returned facts originate from read-only provider evidence",
                "ambiguous selectors never auto-select a resource",
            ),
        ),
        dependencies=frozenset(),
        idempotency_behavior=IdempotencyBehavior.IDEMPOTENT,
        idempotency_key_required=False,
        timeout_seconds=60,
        maximum_attempts=2,
        failure_behavior=(
            "Fail closed without shell, agent, mutation, or first-match fallback."
        ),
        tenant_isolation_required=True,
        client_isolation_required=client_isolation_required,
        stewardship=CapabilityStewardship(
            steward="technology-steward",
            business_justification=(
                "Expose existing authoritative operational records through reusable "
                "governed resources rather than question-specific code."
            ),
            review_interval_days=90,
            retirement_criteria=(
                "Replaced by a broader governed resource interface.",
            ),
            authoritative_change_sources=authoritative_change_sources,
        ),
        created_at=now,
        metadata=metadata,
    )


def _capability_definitions(now: datetime) -> tuple[CapabilityDefinition, ...]:
    itg = ("IT Glue API documentation",)
    at = ("Autotask REST API documentation",)
    ms = ("Microsoft Graph v1.0 documentation",)
    return (
        _read_capability(
            now=now,
            capability_name=DOCUMENTATION_ORGANIZATION_SEARCH,
            display_name="Search Documented Organizations",
            business_purpose="Search authorized IT documentation organization records.",
            resource_types="documentation_organization,organization",
            operation="search",
            selector_keys="name,resource_id,filters,page_number,page_size",
            fact_hints="organization,client,company,name,organization id",
            authoritative_change_sources=itg,
            collection_fact="organizations",
        ),
        _read_capability(
            now=now,
            capability_name=DOCUMENTATION_ORGANIZATION_READ,
            display_name="Read Documented Organization",
            business_purpose="Read one authorized IT documentation organization record.",
            resource_types="documentation_organization,organization",
            operation="read",
            selector_keys="resource_id",
            fact_hints="organization,client,company,name,organization details",
            authoritative_change_sources=itg,
        ),
        _read_capability(
            now=now,
            capability_name=DOCUMENTATION_CONTACT_SEARCH,
            display_name="Search Documented Contacts",
            business_purpose="Search authorized IT documentation contacts.",
            resource_types="documentation_contact,contact",
            operation="search",
            selector_keys=(
                "organization_id,name,resource_id,filters,page_number,page_size"
            ),
            fact_hints="contact,contacts,user,email,phone,title,organization",
            authoritative_change_sources=itg,
            collection_fact="contacts",
        ),
        _read_capability(
            now=now,
            capability_name=DOCUMENTATION_CONTACT_READ,
            display_name="Read Documented Contact",
            business_purpose="Read one authorized IT documentation contact.",
            resource_types="documentation_contact,contact",
            operation="read",
            selector_keys="resource_id",
            fact_hints="contact,user,email,phone,title,organization",
            authoritative_change_sources=itg,
        ),
        _read_capability(
            now=now,
            capability_name=DOCUMENTATION_LOCATION_SEARCH,
            display_name="Search Documented Locations",
            business_purpose="Search authorized IT documentation locations.",
            resource_types="documentation_location,location",
            operation="search",
            selector_keys=(
                "organization_id,name,resource_id,filters,page_number,page_size"
            ),
            fact_hints="location,locations,address,site,office,organization",
            authoritative_change_sources=itg,
            collection_fact="locations",
        ),
        _read_capability(
            now=now,
            capability_name=DOCUMENTATION_LOCATION_READ,
            display_name="Read Documented Location",
            business_purpose="Read one authorized IT documentation location record.",
            resource_types="documentation_location,location",
            operation="read",
            selector_keys="resource_id",
            fact_hints="location,address,site,office,organization",
            authoritative_change_sources=itg,
        ),
        _read_capability(
            now=now,
            capability_name=DOCUMENTATION_CONFIGURATION_SEARCH,
            display_name="Search Documented Configurations",
            business_purpose="Search authorized IT Glue configuration records.",
            resource_types="documentation_configuration,configuration",
            operation="search",
            selector_keys=(
                "organization_id,name,resource_id,filters,page_number,page_size"
            ),
            fact_hints=(
                "configuration,configurations,device,asset,serial number,model,"
                "manufacturer,operating system,organization"
            ),
            authoritative_change_sources=itg,
            collection_fact="configurations",
        ),
        _read_capability(
            now=now,
            capability_name=DOCUMENTATION_CONFIGURATION_READ,
            display_name="Read Documented Configuration",
            business_purpose="Read one authorized IT Glue configuration record.",
            resource_types="documentation_configuration,configuration",
            operation="read",
            selector_keys="resource_id",
            fact_hints=(
                "configuration,device,asset,serial number,model,manufacturer,"
                "operating system,organization"
            ),
            authoritative_change_sources=itg,
        ),
        _read_capability(
            now=now,
            capability_name=DOCUMENTATION_DOCUMENT_SEARCH,
            display_name="Search Documented Policies and Procedures",
            business_purpose="Search authorized IT Glue documents, policies, standards, and SOPs.",
            resource_types="documentation_document,document,policy,procedure,sop",
            operation="search",
            selector_keys=(
                "organization_id,filters,page_number,page_size"
            ),
            fact_hints=(
                "document,documents,policy,policies,procedure,procedures,sop,standard,"
                "guideline,documentation,title,organization"
            ),
            authoritative_change_sources=itg,
            collection_fact="documents",
        ),
        _read_capability(
            now=now,
            capability_name=DOCUMENTATION_DOCUMENT_READ,
            display_name="Read Documented Policy or Procedure",
            business_purpose="Read one authorized IT Glue document by durable identifier.",
            resource_types="documentation_document,document,policy,procedure,sop",
            operation="read",
            selector_keys="resource_id",
            fact_hints=(
                "document,policy,procedure,sop,standard,guideline,documentation,content,title"
            ),
            authoritative_change_sources=itg,
        ),
        _read_capability(
            now=now,
            capability_name=DOCUMENTATION_ATTACHMENT_SEARCH,
            display_name="Search Document Attachments",
            business_purpose="List uploaded files attached to one authorized IT Glue document.",
            resource_types="documentation_attachment,attachment,file",
            operation="search",
            selector_keys="document_id",
            fact_hints="attachment,file,uploaded file,pdf,image,diagram,drawio,document upload",
            authoritative_change_sources=itg,
            collection_fact="document attachments",
        ),
        _read_capability(
            now=now,
            capability_name=DOCUMENTATION_ATTACHMENT_READ,
            display_name="Read Document Attachment Metadata",
            business_purpose="Read metadata for one uploaded file attached to an authorized IT Glue document.",
            resource_types="documentation_attachment,attachment,file",
            operation="read",
            selector_keys="document_id,resource_id",
            fact_hints="attachment,file,filename,mime type,file size,pdf,image,diagram,drawio",
            authoritative_change_sources=itg,
        ),
        _read_capability(
            now=now,
            capability_name=DOCUMENTATION_ATTACHMENT_CONTENT_READ,
            display_name="Read Document Attachment Content",
            business_purpose="Retrieve bounded binary content for one uploaded file attached to an authorized IT Glue document.",
            resource_types="documentation_attachment,attachment,file",
            operation="content_read",
            selector_keys="document_id,resource_id,max_bytes",
            fact_hints="attachment content,file content,view file,open file,pdf,image,diagram,drawio",
            authoritative_change_sources=itg,
        ),
        _read_capability(
            now=now,
            capability_name=DOCUMENTATION_FLEXIBLE_ASSET_SEARCH,
            display_name="Search Documented Flexible Assets",
            business_purpose="Search authorized IT Glue flexible asset records.",
            resource_types="documentation_flexible_asset,flexible_asset,structured_documentation",
            operation="search",
            selector_keys="flexible_asset_type_id,organization_id,name,resource_id,page_number,page_size",
            fact_hints=(
                "flexible asset,flexible assets,structured documentation,network,domain,backup,"
                "application,vendor,internet,wan,documentation,organization"
            ),
            authoritative_change_sources=itg,
            collection_fact="flexible assets",
        ),
        _read_capability(
            now=now,
            capability_name=DOCUMENTATION_FLEXIBLE_ASSET_READ,
            display_name="Read Documented Flexible Asset",
            business_purpose="Read one authorized IT Glue flexible asset by durable identifier.",
            resource_types="documentation_flexible_asset,flexible_asset,structured_documentation",
            operation="read",
            selector_keys="resource_id",
            fact_hints=(
                "flexible asset,structured documentation,network,domain,backup,application,vendor,"
                "internet,wan,documentation,organization"
            ),
            authoritative_change_sources=itg,
        ),
        _read_capability(
            now=now,
            capability_name=DOCUMENTATION_FLEXIBLE_ASSET_TYPE_SEARCH,
            display_name="Search Flexible Asset Types",
            business_purpose="Enumerate authorized IT Glue flexible asset types.",
            resource_types="documentation_flexible_asset_type,flexible_asset_type,structured_documentation_schema",
            operation="search",
            selector_keys="name,resource_id,filters,page_number,page_size",
            fact_hints=(
                "flexible asset type,flexible asset types,structured documentation type,"
                "documentation schema,asset type"
            ),
            authoritative_change_sources=itg,
            collection_fact="flexible asset types",
        ),
        _read_capability(
            now=now,
            capability_name=DOCUMENTATION_FLEXIBLE_ASSET_TYPE_READ,
            display_name="Read Flexible Asset Type",
            business_purpose="Read one authorized IT Glue flexible asset type.",
            resource_types="documentation_flexible_asset_type,flexible_asset_type,structured_documentation_schema",
            operation="read",
            selector_keys="resource_id",
            fact_hints="flexible asset type,structured documentation type,documentation schema,asset type",
            authoritative_change_sources=itg,
        ),
        _read_capability(
            now=now,
            capability_name=SERVICE_COMPANY_SEARCH,
            display_name="Search Service Companies",
            business_purpose="Search authorized service-management company records.",
            resource_types="service_company,organization",
            operation="search",
            selector_keys=(
                "name,resource_id,filters,page_size,after_resource_id"
            ),
            fact_hints="company,client,organization,account,status,phone,address",
            authoritative_change_sources=at,
            collection_fact="companies",
            resource_schema={"id": 0, "companyName": "", "isActive": True},
            query_filter_bindings={"id": {"eq": "resource_id"}},
            field_descriptions={
                "id": "Autotask company identifier",
                "companyName": "service company/client display name",
            },
        ),
        _read_capability(
            now=now,
            capability_name=SERVICE_COMPANY_READ,
            display_name="Read Service Company",
            business_purpose="Read one authorized service-management company record.",
            resource_types="service_company,organization",
            operation="read",
            selector_keys="resource_id",
            fact_hints="company,client,organization,account,status,phone,address",
            authoritative_change_sources=at,
        ),
        _read_capability(
            now=now,
            capability_name=SERVICE_CONTRACT_SEARCH,
            display_name="Search Service Contracts",
            business_purpose="Search authorized Autotask contracts for one exact client company.",
            resource_types="service_contract,contract,billing_agreement",
            operation="search",
            selector_keys=(
                "company_id,contract_name,contract_number,status,contract_type,"
                "contract_category,resource_id,filters,page_size,after_resource_id"
            ),
            fact_hints=(
                "contract,contracts,agreement,recurring service agreement,billing contract,"
                "contract name,contract number,status,type,category,start date,end date,company"
            ),
            authoritative_change_sources=at,
            collection_fact="contracts",
            client_isolation_required=True,
        ),
        _read_capability(
            now=now,
            capability_name=SERVICE_CONTRACT_READ,
            display_name="Read Service Contract",
            business_purpose="Read one exact Autotask contract within one exact client company boundary.",
            resource_types="service_contract,contract,billing_agreement",
            operation="read",
            selector_keys="company_id,resource_id",
            fact_hints=(
                "contract,agreement,billing contract,contract name,contract number,status,type,"
                "category,start date,end date,company"
            ),
            authoritative_change_sources=at,
            client_isolation_required=True,
        ),
        _read_capability(
            now=now,
            capability_name=SERVICE_CONTACT_SEARCH,
            display_name="Search Service Contacts",
            business_purpose="Search authorized service-management contacts.",
            resource_types="service_contact,contact",
            operation="search",
            selector_keys=(
                "company_id,first_name,last_name,email,resource_id,filters,"
                "page_size,after_resource_id"
            ),
            fact_hints="contact,contacts,user,email,phone,title,company",
            authoritative_change_sources=at,
            collection_fact="contacts",
        ),
        _read_capability(
            now=now,
            capability_name=SERVICE_CONTACT_READ,
            display_name="Read Service Contact",
            business_purpose="Read one authorized service-management contact.",
            resource_types="service_contact,contact",
            operation="read",
            selector_keys="resource_id",
            fact_hints="contact,user,email,phone,title,company",
            authoritative_change_sources=at,
        ),
        _read_capability(
            now=now,
            capability_name=SERVICE_RESOURCE_SEARCH,
            display_name="Search Service Resources",
            business_purpose="Search authorized service-management technician/resource identities.",
            resource_types="service_resource,technician,service_person",
            operation="search",
            selector_keys="resource_id,first_name,last_name,email,filters,page_size,after_resource_id",
            fact_hints="resource,technician,assigned technician,service person,email,first name,last name,active",
            authoritative_change_sources=at,
            collection_fact="service resources",
        ),
        _read_capability(
            now=now,
            capability_name=SERVICE_RESOURCE_READ,
            display_name="Read Service Resource",
            business_purpose="Read one exact authorized service-management technician/resource identity.",
            resource_types="service_resource,technician,service_person",
            operation="read",
            selector_keys="resource_id",
            fact_hints="resource,technician,assigned technician,service person,email,first name,last name,active",
            authoritative_change_sources=at,
        ),
        _read_capability(
            now=now,
            capability_name=SERVICE_TICKET_SEARCH,
            display_name="Search Service Tickets",
            business_purpose="Search authorized service-management tickets.",
            resource_types="service_ticket,ticket",
            operation="search",
            selector_keys=(
                "ticket_number,company_id,status,created_after,created_before,"
                "resource_id,filters,page_size,after_resource_id"
            ),
            fact_hints=(
                "ticket,tickets,ticket number,title,status,queue,priority,assigned,"
                "due date,issue,description,company"
            ),
            authoritative_change_sources=at,
            collection_fact="tickets",
        ),
        _read_capability(
            now=now,
            capability_name=SERVICE_TICKET_COUNT,
            display_name="Count Service Tickets",
            business_purpose=(
                "Count authorized service-management tickets matching bounded selectors "
                "without retrieving ticket records."
            ),
            resource_types="service_ticket,ticket",
            operation="count",
            selector_keys=(
                "ticket_number,company_id,status,created_after,created_before,"
                "resource_id,filters"
            ),
            fact_hints=(
                "count,how many,number of tickets,ticket count,tickets,status,new tickets,"
                "open tickets,company"
            ),
            authoritative_change_sources=at,
            canonical_facts="count",
        ),
        _read_capability(
            now=now,
            capability_name=SERVICE_TICKET_READ,
            display_name="Read Service Ticket",
            business_purpose="Read one authorized service-management ticket.",
            resource_types="service_ticket,ticket",
            operation="read",
            selector_keys="resource_id,ticket_id",
            fact_hints=(
                "ticket,ticket number,title,status,queue,priority,assigned,due date,"
                "issue,description,company"
            ),
            authoritative_change_sources=at,
        ),
        _read_capability(
            now=now,
            capability_name=SERVICE_TICKET_NOTES_SEARCH,
            display_name="Read Service Ticket Notes",
            business_purpose="Read notes associated with one authorized service ticket.",
            resource_types="service_ticket_note,ticket_note,ticket",
            operation="search",
            selector_keys="ticket_id,resource_id",
            fact_hints="ticket note,ticket notes,note,notes,update,work note,description",
            authoritative_change_sources=at,
            collection_fact="ticket notes",
        ),
        _read_capability(
            now=now,
            capability_name=SERVICE_TICKET_TIME_ENTRY_SEARCH,
            display_name="Search Service Ticket Labor Entries",
            business_purpose="Read actual technician labor entries for one exact authorized Autotask ticket.",
            resource_types="service_ticket_time_entry,ticket_time_entry,technician_labor",
            operation="search",
            selector_keys="company_id,ticket_id,page_size,after_resource_id",
            fact_hints="time entries,technician time,labor,work hours,worked on ticket,work performed",
            authoritative_change_sources=at,
            collection_fact="ticket labor time entries",
        ),
        _read_capability(
            now=now,
            capability_name=SERVICE_NOTIFICATION_HISTORY_SEARCH,
            display_name="Search Service Notification History",
            business_purpose="Search bounded Autotask notification history for one authorized company or ticket.",
            resource_types="service_notification,notification_history,notification_template",
            operation="search",
            selector_keys="company_id,ticket_id,template_name,page_size,after_resource_id",
            fact_hints="notification,notification history,notification template,template,email sent,recipient",
            authoritative_change_sources=at,
            collection_fact="notification history",
        ),
        _read_capability(
            now=now,
            capability_name=SERVICE_TICKET_ATTACHMENT_SEARCH,
            display_name="Search Service Ticket Attachments",
            business_purpose="List attachment metadata for one exact authorized service ticket without exposing file content.",
            resource_types="service_ticket_attachment,ticket_attachment,attachment,file",
            operation="search",
            selector_keys="company_id,ticket_id",
            fact_hints="ticket attachment,attachments,file,filename,title,publish,attachment type,file size",
            authoritative_change_sources=at,
            collection_fact="ticket attachments",
            client_isolation_required=True,
        ),
        _read_capability(
            now=now,
            capability_name=SERVICE_TICKET_ATTACHMENT_READ,
            display_name="Read Service Ticket Attachment Metadata",
            business_purpose="Read metadata for one exact attachment on one exact authorized service ticket without exposing file content.",
            resource_types="service_ticket_attachment,ticket_attachment,attachment,file",
            operation="read",
            selector_keys="company_id,ticket_id,resource_id",
            fact_hints="ticket attachment,file,filename,title,publish,attachment type,file size,creator",
            authoritative_change_sources=at,
            client_isolation_required=True,
        ),
        _read_capability(
            now=now,
            capability_name=SERVICE_TICKET_ATTACHMENT_CONTENT_READ,
            display_name="Read Service Ticket Attachment Content",
            business_purpose="Retrieve bounded content for one exact attachment on one exact authorized service ticket as untrusted evidence.",
            resource_types="service_ticket_attachment,ticket_attachment,attachment,file",
            operation="content_read",
            selector_keys="company_id,ticket_id,resource_id,max_bytes",
            fact_hints="ticket attachment content,file content,open attachment,view attachment,pdf,image,log,document",
            authoritative_change_sources=at,
            client_isolation_required=True,
        ),
        _read_capability(
            now=now,
            capability_name=SERVICE_CONFIGURATION_SEARCH,
            display_name="Search Service Configuration Items",
            business_purpose="Search authorized service-management configuration items.",
            resource_types="service_configuration,configuration",
            operation="search",
            selector_keys=(
                "company_id,name,serial_number,resource_id,filters,page_size,after_resource_id"
            ),
            fact_hints=(
                "configuration item,configuration items,device,asset,serial number,"
                "reference name,product,company,status"
            ),
            authoritative_change_sources=at,
            collection_fact="configuration items",
            resource_schema={
                "id": 0, "companyID": 0, "serialNumber": "",
                "referenceNumber": "", "referenceTitle": "", "isActive": True,
            },
            query_filter_bindings={
                "id": {"eq": "resource_id"},
                "companyID": {"eq": "company_id"},
                "serialNumber": {"eq": "serial_number"},
            },
            field_descriptions={
                "serialNumber": "configuration item serial number; safe for exact unique lookup",
                "companyID": "Autotask company identifier owning this configuration item",
                "referenceNumber": "service configuration reference/device identifier",
                "referenceTitle": "service configuration display title/model",
            },
        ),
        _read_capability(
            now=now,
            capability_name=SERVICE_CONFIGURATION_READ,
            display_name="Read Service Configuration Item",
            business_purpose="Read one authorized service-management configuration item.",
            resource_types="service_configuration,configuration",
            operation="read",
            selector_keys="resource_id",
            fact_hints=(
                "configuration item,device,asset,serial number,reference name,"
                "product,company,status"
            ),
            authoritative_change_sources=at,
        ),
        _read_capability(
            now=now,
            capability_name=SERVICE_PRODUCT_SEARCH,
            display_name="Search Service Products",
            business_purpose="Search authorized Autotask product catalog records.",
            resource_types="service_product,product,catalog_item",
            operation="search",
            selector_keys="name,sku,resource_id,filters,page_size,after_resource_id",
            fact_hints="product,products,catalog,item,sku,part number,unit cost,unit price,inventory",
            authoritative_change_sources=at,
            collection_fact="products",
        ),
        _read_capability(
            now=now,
            capability_name=SERVICE_PRODUCT_READ,
            display_name="Read Service Product",
            business_purpose="Read one authorized Autotask product catalog record.",
            resource_types="service_product,product,catalog_item",
            operation="read",
            selector_keys="resource_id",
            fact_hints="product,catalog item,sku,part number,unit cost,unit price,inventory",
            authoritative_change_sources=at,
        ),
        _read_capability(
            now=now,
            capability_name=SERVICE_INVENTORY_ITEM_SEARCH,
            display_name='Read Exact Autotask Inventory by Product and Location',
            business_purpose=('Read-only product/location quantity-on-hand, picked and reserved evidence; '
                              'no stock mutation or reservation implied.'),
            resource_types='service_inventory_item,autotask_inventory_item',
            operation='search',
            selector_keys='product_id,inventory_location_id',
            fact_hints='Autotask InventoryItems quantityOnHand, quantityPicked, quantityReserved, stock location',
            authoritative_change_sources=at,
            collection_fact='inventory items',
        ),
        _read_capability(
            now=now,
            capability_name=SERVICE_PRODUCT_VENDOR_SEARCH,
            display_name="Search Product Vendors",
            business_purpose="Search vendor associations for one authorized Autotask product.",
            resource_types="service_product_vendor,product_vendor,vendor",
            operation="search",
            selector_keys="product_id,vendor_id,filters,page_size,after_resource_id",
            fact_hints="product vendor,vendor association,supplier,product supplier",
            authoritative_change_sources=at,
            collection_fact="product vendors",
        ),
        _read_capability(
            now=now,
            capability_name=SERVICE_SERVICE_SEARCH,
            display_name="Search Service Catalog Services",
            business_purpose="Search authorized Autotask recurring service catalog records.",
            resource_types="service_catalog_service,service,catalog_item",
            operation="search",
            selector_keys="name,resource_id,filters,page_size,after_resource_id",
            fact_hints="service,services,recurring service,catalog,billing service",
            authoritative_change_sources=at,
            collection_fact="services",
        ),
        _read_capability(
            now=now,
            capability_name=SERVICE_SERVICE_READ,
            display_name="Read Service Catalog Service",
            business_purpose="Read one authorized Autotask recurring service catalog record.",
            resource_types="service_catalog_service,service,catalog_item",
            operation="read",
            selector_keys="resource_id",
            fact_hints="service,recurring service,catalog,billing service",
            authoritative_change_sources=at,
        ),
        _read_capability(
            now=now,
            capability_name=SERVICE_SERVICE_BUNDLE_SEARCH,
            display_name="Search Service Bundles",
            business_purpose="Search authorized Autotask service bundle catalog records.",
            resource_types="service_bundle,catalog_item",
            operation="search",
            selector_keys="name,resource_id,filters,page_size,after_resource_id",
            fact_hints="service bundle,bundle,recurring service bundle,catalog",
            authoritative_change_sources=at,
            collection_fact="service bundles",
            named_lookup_aliases={"service_bundle": "service bundle,bundle,recurring service bundle"},
            resource_schema={"id": 0, "name": ""},
        ),
        _read_capability(
            now=now,
            capability_name=SERVICE_SERVICE_BUNDLE_READ,
            display_name="Read Service Bundle",
            business_purpose="Read one authorized Autotask service bundle catalog record.",
            resource_types="service_bundle,catalog_item",
            operation="read",
            selector_keys="resource_id",
            fact_hints="service bundle,bundle,recurring service bundle,catalog",
            authoritative_change_sources=at,
        ),
        _read_capability(
            now=now,
            capability_name=SERVICE_PURCHASE_ORDER_SEARCH,
            display_name="Search Purchase Orders",
            business_purpose="Search authorized Autotask purchase orders.",
            resource_types="service_purchase_order,purchase_order,procurement",
            operation="search",
            selector_keys="purchase_order_number,vendor_id,vendor_invoice_number,resource_id,filters,page_size,after_resource_id",
            fact_hints="purchase order,po,vendor invoice,procurement,vendor,supplier",
            authoritative_change_sources=at,
            collection_fact="purchase orders",
        ),
        _read_capability(
            now=now,
            capability_name=SERVICE_PURCHASE_ORDER_READ,
            display_name="Read Purchase Order",
            business_purpose="Read one authorized Autotask purchase order.",
            resource_types="service_purchase_order,purchase_order,procurement",
            operation="read",
            selector_keys="resource_id",
            fact_hints="purchase order,po,vendor invoice,procurement,vendor,supplier",
            authoritative_change_sources=at,
        ),
        _read_capability(
            now=now,
            capability_name=SERVICE_PURCHASE_ORDER_ITEM_SEARCH,
            display_name="Search Purchase Order Items",
            business_purpose="Search line items associated with one authorized Autotask purchase order.",
            resource_types="service_purchase_order_item,purchase_order_item,procurement",
            operation="search",
            selector_keys="purchase_order_id,product_id,resource_id,filters,page_size,after_resource_id",
            fact_hints="purchase order item,po line,line item,ordered product,quantity,unit cost",
            authoritative_change_sources=at,
            collection_fact="purchase order items",
        ),
        _read_capability(
            now=now,
            capability_name=SERVICE_TICKET_CHARGE_SEARCH,
            display_name="Search Ticket Charges",
            business_purpose="Search authorized Autotask product/material charges on service tickets.",
            resource_types="service_ticket_charge,ticket_charge,billing_item",
            operation="search",
            selector_keys="ticket_id,product_id,resource_id,is_billed,filters,page_size,after_resource_id",
            fact_hints="ticket charge,billable product,material cost,ticket billing,product charge,quantity,unit price",
            authoritative_change_sources=at,
            collection_fact="ticket charges",
        ),
        _read_capability(
            now=now,
            capability_name=SERVICE_TICKET_CHARGE_READ,
            display_name="Read Ticket Charge",
            business_purpose="Read one authorized Autotask product/material charge on a service ticket.",
            resource_types="service_ticket_charge,ticket_charge,billing_item",
            operation="read",
            selector_keys="resource_id",
            fact_hints="ticket charge,billable product,material cost,ticket billing,product charge,quantity,unit price",
            authoritative_change_sources=at,
        ),
        _read_capability(
            now=now,
            capability_name=SERVICE_INVOICE_SEARCH,
            display_name="Search Customer Invoices",
            business_purpose="Search authorized Autotask customer invoices for billing reconciliation.",
            resource_types="service_invoice,invoice,billing",
            operation="search",
            selector_keys="company_id,invoice_number,resource_id,filters,page_size,after_resource_id",
            fact_hints="customer invoice,invoice number,billing date,invoice status,total",
            authoritative_change_sources=at,
            collection_fact="customer invoices",
        ),
        _read_capability(
            now=now,
            capability_name=SERVICE_INVOICE_READ,
            display_name="Read Customer Invoice",
            business_purpose="Read one authorized Autotask customer invoice for billing reconciliation.",
            resource_types="service_invoice,invoice,billing",
            operation="read",
            selector_keys="resource_id",
            fact_hints="customer invoice,invoice number,billing date,invoice status,total",
            authoritative_change_sources=at,
        ),
        _read_capability(
            now=now,
            capability_name=SERVICE_BILLING_ITEM_SEARCH,
            display_name="Search Invoice Billing Items",
            business_purpose="Search exact Autotask invoice billing lines for charge-to-invoice reconciliation.",
            resource_types="service_billing_item,billing_item,invoice_line",
            operation="search",
            selector_keys="invoice_id,ticket_id,ticket_charge_id,resource_id,filters,page_size,after_resource_id",
            fact_hints="invoice line,billing item,ticket charge,quantity,unit price,invoice",
            authoritative_change_sources=at,
            collection_fact="invoice billing items",
        ),
        _read_capability(
            now=now,
            capability_name=SERVICE_BILLING_ITEM_READ,
            display_name="Read Invoice Billing Item",
            business_purpose="Read one exact Autotask billing item from a customer invoice.",
            resource_types="service_billing_item,billing_item,invoice_line",
            operation="read",
            selector_keys="resource_id",
            fact_hints="invoice line,billing item,ticket charge,quantity,unit price,invoice",
            authoritative_change_sources=at,
        ),
        _read_capability(
            now=now,
            capability_name=SERVICE_QUOTE_SEARCH,
            display_name="Search Client Quotes",
            business_purpose="Search authorized Autotask client quotes for procurement idempotency and readback.",
            resource_types="service_quote,quote,sales",
            operation="search",
            selector_keys="company_id,opportunity_id,external_quote_number,resource_id,filters,page_size,after_resource_id",
            fact_hints="quote,client quote,opportunity,external quote number",
            authoritative_change_sources=at,
            collection_fact="client quotes",
        ),
        _read_capability(
            now=now,
            capability_name=SERVICE_QUOTE_READ,
            display_name="Read Client Quote",
            business_purpose="Read one authorized Autotask client quote.",
            resource_types="service_quote,quote,sales",
            operation="read",
            selector_keys="resource_id",
            fact_hints="quote,client quote,opportunity",
            authoritative_change_sources=at,
        ),
        _read_capability(
            now=now,
            capability_name=SERVICE_OPPORTUNITY_SEARCH,
            display_name="Search Opportunities",
            business_purpose="Search authorized Autotask opportunities used by client quotes.",
            resource_types="service_opportunity,opportunity,sales",
            operation="search",
            selector_keys="company_id,title,resource_id,filters,page_size,after_resource_id",
            fact_hints="opportunity,sales opportunity,client quote",
            authoritative_change_sources=at,
            collection_fact="opportunities",
        ),
        _read_capability(
            now=now,
            capability_name=SERVICE_OPPORTUNITY_READ,
            display_name="Read Opportunity",
            business_purpose="Read one authorized Autotask opportunity used by a client quote.",
            resource_types="service_opportunity,opportunity,sales",
            operation="read",
            selector_keys="resource_id",
            fact_hints="opportunity,sales opportunity,client quote",
            authoritative_change_sources=at,
        ),
        _read_capability(
            now=now,
            capability_name=SERVICE_ENTITY_SEARCH,
            display_name="Search Additional Autotask PSA Entities",
            business_purpose=(
                "Read bounded projects, tasks, service calls and related records "
                "through the existing authenticated Autotask provider query path."
            ),
            resource_types="service_entity,project,project_task,service_call,project_note,ticket_configuration_relation,contract,inventory_item,purchase_order,invoice",
            operation="search",
            selector_keys="entity,resource_id,filters,page_size,after_resource_id",
            fact_hints="Autotask projects, project tasks, service calls, project notes, ticket associations, other Autotask PSA records",
            authoritative_change_sources=at,
            collection_fact="Autotask service-management records",
        ),
        _read_capability(
            now=now,
            capability_name=SERVICE_ENTITY_READ,
            display_name="Read Exact Additional Autotask PSA Entity",
            business_purpose="Read an exact authorized Autotask project, task, service call or related entity record.",
            resource_types="service_entity,project,project_task,service_call,project_note,ticket_configuration_relation,contract,inventory_item,purchase_order,invoice",
            operation="read",
            selector_keys="entity,resource_id",
            fact_hints="Autotask project detail, task detail, service call detail, project notes, related record",
            authoritative_change_sources=at,
        ),
        _read_capability(
            now=now,
            capability_name=SERVICE_ENTITY_DESCRIBE,
            display_name="Describe Service Entity Schema",
            business_purpose=(
                "Read the provider schema for an approved service-management entity so "
                "new fields can be queried without question-specific code."
            ),
            resource_types="service_schema",
            operation="describe",
            selector_keys="entity",
            fact_hints="schema,entity metadata,entity information,permissions",
            authoritative_change_sources=at,
        ),
        _read_capability(
            now=now,
            capability_name=SERVICE_ENTITY_FIELDS_DESCRIBE,
            display_name="Describe Service Entity Fields",
            business_purpose=(
                "Read provider field metadata and tenant-specific picklist values for an "
                "approved service-management entity."
            ),
            resource_types="service_schema,service_field_schema",
            operation="describe_fields",
            selector_keys="entity",
            fact_hints="fields,field names,picklist,picklist values,field metadata,schema",
            authoritative_change_sources=at,
        ),
        _read_capability(
            now=now,
            capability_name=SERVICE_ENTITY_UDF_FIELDS_DESCRIBE,
            display_name="Describe Service Entity Custom Fields",
            business_purpose="Read provider UDF field metadata, not custom-field values.",
            resource_types="service_schema,service_field_schema",
            operation="describe_udf_fields",
            selector_keys="entity",
            fact_hints="custom fields,udf,user defined fields,field schema,Autotask UDF",
            authoritative_change_sources=at,
        ),
        _read_capability(
            now=now,
            capability_name=IDENTITY_USER_SEARCH,
            display_name="Search Microsoft Entra Users",
            business_purpose=(
                "Search the authenticated tenant's Microsoft Entra users by one exact "
                "identity selector."
            ),
            resource_types="identity_user,user,entra_user",
            operation="search",
            selector_keys="email,user_principal_name,display_name,page_size",
            fact_hints=(
                "Microsoft Entra user,Entra user,user account,UPN,email,display name,"
                "enabled account,directory user"
            ),
            authoritative_change_sources=ms,
            collection_fact="users",
            canonical_facts="id,display_name,email,user_principal_name,account_enabled",
        ),
        _read_capability(
            now=now, capability_name=IDENTITY_AUTHENTICATION_METHODS_READ, display_name="Read Entra Authentication Methods",
            business_purpose="Read registered authentication method types for one exact Entra user in the authenticated tenant.",
            resource_types="identity_authentication_methods,identity_user,entra_user", operation="read", selector_keys="user_id",
            fact_hints="MFA,authentication methods,registered methods,passwordless,FIDO2,Authenticator", authoritative_change_sources=ms,
            canonical_facts="user_id,method_type,count",
        ),
        _read_capability(
            now=now, capability_name=IDENTITY_CONDITIONAL_ACCESS_SEARCH, display_name="Search Entra Conditional Access Policies",
            business_purpose="Read bounded Conditional Access policy configuration in the authenticated tenant.",
            resource_types="identity_conditional_access,conditional_access,policy", operation="search", selector_keys="page_size",
            fact_hints="Conditional Access,MFA policy,legacy authentication,grant controls,session controls", authoritative_change_sources=ms,
            collection_fact="conditional access policies", canonical_facts="id,display_name,state,conditions,grant_controls,session_controls",
        ),
        _read_capability(
            now=now, capability_name=IDENTITY_DIRECTORY_ROLE_SEARCH, display_name="Search Entra Directory Roles",
            business_purpose="Read bounded activated directory roles in the authenticated tenant.", resource_types="identity_directory_role,directory_role,privileged_role",
            operation="search", selector_keys="page_size", fact_hints="directory roles,privileged roles,Global Administrator,admin roles", authoritative_change_sources=ms,
            collection_fact="directory roles", canonical_facts="id,display_name,role_template_id",
        ),
        _read_capability(
            now=now, capability_name=IDENTITY_DIRECTORY_ROLE_MEMBERS_SEARCH, display_name="Search Entra Directory Role Members",
            business_purpose="Read bounded members of one exact activated Entra directory role.", resource_types="identity_directory_role_member,directory_role_member,privileged_identity",
            operation="search", selector_keys="role_id,page_size", fact_hints="role members,privileged accounts,Global Administrator members,admin accounts", authoritative_change_sources=ms,
            collection_fact="directory role members", canonical_facts="id,display_name,user_principal_name,account_enabled,object_type",
        ),
        _read_capability(
            now=now,
            capability_name=IDENTITY_USER_READ,
            display_name="Read Microsoft Entra User",
            business_purpose=(
                "Read one Microsoft Entra user from the authenticated tenant by durable "
                "Microsoft object identifier."
            ),
            resource_types="identity_user,user,entra_user",
            operation="read",
            selector_keys="resource_id",
            fact_hints=(
                "Microsoft Entra user,Entra user,user account,UPN,email,display name,"
                "enabled account,directory user"
            ),
            authoritative_change_sources=ms,
            canonical_facts="id,display_name,email,user_principal_name,account_enabled",
        ),
        _read_capability(
            now=now,
            capability_name=COMMUNICATION_MAIL_MESSAGE_SEARCH,
            display_name="Search Approved Mailbox Messages",
            business_purpose="Search sender, subject, and message-body text in one explicitly approved AOT mailbox, continuing all available result pages.",
            resource_types="communication_mail_message,email_message,mailbox_message",
            operation="search",
            selector_keys="mailbox,sender,received_after,received_before,page_size,search_text,page_cursor",
            fact_hints="mailbox,email,message,mail body,full text,email content,receipt,invoice,vendor order,ETA,shipping,tracking,backorder,delivery",
            authoritative_change_sources=ms,
            collection_fact="mail messages",
            canonical_facts="id,subject,sender,received_at,has_attachments,internet_message_id,conversation_id,folder_id,next_page_cursor,coverage_complete",
        ),
        _read_capability(
            now=now,
            capability_name=COMMUNICATION_MAIL_MESSAGE_READ,
            display_name="Read Approved Mailbox Message",
            business_purpose="Read one exact message from one explicitly approved AOT mailbox.",
            resource_types="communication_mail_message,email_message,mailbox_message",
            operation="read",
            selector_keys="mailbox,message_id",
            fact_hints="email body,message body,vendor update,order confirmation,ETA,shipping,tracking,invoice",
            authoritative_change_sources=ms,
            canonical_facts="id,subject,sender,received_at,body_type,body,body_preview,folder_id,folder_name",
        ),
        _read_capability(
            now=now,
            capability_name=COMMUNICATION_MAIL_ATTACHMENT_SEARCH,
            display_name="Search Mail Attachment Metadata",
            business_purpose="Read bounded attachment metadata for one exact approved mailbox message without exposing attachment content.",
            resource_types="communication_mail_attachment,email_attachment",
            operation="search",
            selector_keys="mailbox,message_id,page_size",
            fact_hints="attachment,invoice attachment,packing slip,shipping document",
            authoritative_change_sources=ms,
            collection_fact="mail attachment metadata",
            canonical_facts="id,name,content_type,size,is_inline,modified_at",
        ),
        _read_capability(
            now=now,
            capability_name=COMMUNICATION_MAIL_ATTACHMENT_HASH_READ,
            display_name="Hash Exact Mail Attachment",
            business_purpose="Compute SHA-256 of one bounded non-inline file attachment in an approved mailbox without exposing content.",
            resource_types="communication_mail_attachment,email_attachment",
            operation="read",
            selector_keys="mailbox,message_id,attachment_id,max_bytes",
            fact_hints="mail attachment hash,invoice provenance,document checksum,sha256",
            authoritative_change_sources=ms,
            canonical_facts="mailbox,message_id,attachment_id,sha256,size_bytes,content_exposed",
        ),
        _read_capability(
            now=now,
            capability_name=COMMUNICATION_MAIL_ATTACHMENT_DOCUMENT_FACTS_READ,
            display_name="Identify Exact Mail Attachment",
            business_purpose="Derive bounded document identity facts inside an explicitly approved business intake scope; never expose raw content.",
            resource_types="communication_mail_attachment,email_attachment",
            operation="read",
            selector_keys="mailbox,message_id,attachment_id",
            fact_hints="document identity,invoice number,billing entity,attachment provenance",
            authoritative_change_sources=ms,
            canonical_facts="mailbox,message_id,attachment_id,sha256,size_bytes,content_exposed,document_facts",
        ),
    )


def _provider(
    *,
    now: datetime,
    provider_id: str,
    display_name: str,
    capabilities: frozenset[str],
    authority: str,
    vendor_change_sources: tuple[str, ...],
) -> ExecutionProvider:
    return ExecutionProvider(
        provider_id=provider_id,
        display_name=display_name,
        provider_type=ProviderType.EXTERNAL_CONNECTOR,
        lifecycle_status=ProviderLifecycle.PLANNED,
        health_status=ProviderHealth.UNKNOWN,
        approval_status=ProviderApproval.PILOT,
        execution_modes=frozenset({"deterministic"}),
        capabilities=capabilities,
        supported_classifications=frozenset({"internal"}),
        regions=frozenset(),
        limits=ProviderLimits(
            maximum_concurrent_executions=5,
            maximum_requests_per_minute=60,
            maximum_execution_seconds=60,
        ),
        features=ProviderFeatures(structured_output=True),
        pricing_profile_id="zero-cost-foundation",
        stewardship=ProviderStewardship(
            technology_steward="technology-steward",
            business_justification=(
                f"{display_name} is an existing operational authority; Jason reads it "
                "through the governed connector boundary instead of duplicating state."
            ),
            review_interval_days=90,
            last_reviewed_at=now,
            retirement_criteria=(
                f"{display_name} is no longer an approved authority for {authority}."
            ),
            vendor_change_sources=vendor_change_sources,
            operational_owner="AOT IT Operations",
            approval_owner="Jason Architecture Authority",
        ),
        created_at=now,
        metadata={
            "connector_id": provider_id,
            "resource_authority": authority,
            "activation_state": "awaiting_provider_backed_acceptance",
        },
    )


def register_provider_read_foundation(
    *,
    capabilities: CapabilityRegistryService,
    providers: ExecutionProviderRegistryService,
    now: datetime,
) -> None:
    """Register governed provider read foundations without activating MCP reads."""

    for definition in _capability_definitions(now):
        capabilities.register(definition)

    providers.register(
        _provider(
            now=now,
            provider_id=IT_GLUE_PROVIDER,
            display_name="IT Glue",
            capabilities=IT_GLUE_CAPABILITIES,
            authority="client_documentation",
            vendor_change_sources=("IT Glue API documentation",),
        )
    )
    providers.register(
        _provider(
            now=now,
            provider_id=AUTOTASK_PROVIDER,
            display_name="Autotask PSA",
            capabilities=AUTOTASK_CAPABILITIES,
            authority="service_management",
            vendor_change_sources=("Autotask REST API documentation",),
        )
    )
    providers.register(
        _provider(
            now=now,
            provider_id=MICROSOFT_GRAPH_PROVIDER,
            display_name="Microsoft Entra Directory",
            capabilities=MICROSOFT_GRAPH_CAPABILITIES,
            authority="identity_directory",
            vendor_change_sources=("Microsoft Graph v1.0 documentation",),
        )
    )
