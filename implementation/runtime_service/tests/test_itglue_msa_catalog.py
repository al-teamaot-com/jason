"""Existing Jason connector reuse for scoped MSA mapping metadata reads."""
import json

import pytest

from connectors.core.contracts import ConnectorResult
from jason_runtime.itglue_msa_catalog import ExistingItGlueMsaCatalog
from jason_runtime.itglue_msa_mapping import MsaMappingError

from test_itglue_msa_mapping import FakeCatalog, POLICY


class ConnectorSpy:
    def __init__(self, provider):
        self.provider_name = provider
        self.calls = []
        self.catalog = FakeCatalog()

    def execute(self, request):
        self.calls.append(request)
        cap = request.context.capability
        a = request.arguments
        if cap == "autotask.company.get":
            row = dict(self.catalog.company_row)
            row["userDefinedFields"] = [
                {"name": "Status", "value": row.pop("accountStatus")}
            ]
            data = {"item": row}
        elif cap == "autotask.company.search":
            search = json.loads(a["search"])
            assert search["MaxRecords"] == 25
            assert search["filter"][0]["field"] == "companyName"
            data = {"items": [dict(self.catalog.company_row)],
                    "pageDetails": {"count": 1}}
        elif cap == "autotask.contract.search":
            search = json.loads(a["search"])
            assert search["filter"] == [
                {"op": "eq", "field": "companyID", "value": 101},
            ]
            data = {"items": [dict(x, description="SHOULD NEVER LEAK") for x in self.catalog.contract_rows],
                    "pageDetails": {"count": 3}}
        elif cap == "it_glue.organization.get":
            assert a == {"organization_id": 202}
            data = {"data": {"id": "202", "type": "organizations",
                    "attributes": {"name": "Example Managed Client",
                     "organization-status-name": "Active",
                     "short-name": "C-9001", "psa-integration": "enabled",
                     "sync-active": True,
                     "private-api-secret": "NEVER EXPOSE"}}}
        elif cap == "it_glue.entity.query":
            assert a["entity"] == "Organizations"
            data = {"data": [{"id": "202", "type": "organizations",
                              "attributes": {"name": "Example Managed Client",
                                             "organization-status-name": "Active",
                                             "short-name": "C-9001",
                                             "psa-integration": "enabled"}}],
                    "meta": {"total-pages": 1}}
        else:
            raise AssertionError(cap)
        return ConnectorResult(capability=cap, provider=self.provider_name, data=data)


@pytest.fixture
def adapters():
    at, itg = ConnectorSpy("autotask"), ConnectorSpy("it_glue")
    catalog = ExistingItGlueMsaCatalog(
        autotask=at, itglue=itg, actor_identity="owner-jason-identity", policy=POLICY,
    )
    return catalog, at, itg


def test_existing_connectors_bound_to_observe_and_exact_company(adapters):
    catalog, at, itg = adapters
    company = catalog.company(101)
    contracts = catalog.contracts(101)
    org = catalog.itglue_organization(202)
    assert company["id"] == 101
    assert company["companyType"] == 1
    assert company["companyNumber"] == "C-9001"
    assert company["accountStatus"] == "Active"
    assert len(contracts) == 3
    assert set(contracts[0]) == {
        "id", "companyID", "contractName", "contractCategory",
        "contractType", "status", "startDate", "endDate",
    }
    assert "SHOULD NEVER LEAK" not in str(contracts)
    assert "NEVER EXPOSE" not in str(org)
    assert org["attributes"]["short-name"] == "C-9001"
    assert org["attributes"]["psa-integration"] == "enabled"
    assert [x.context.client_id for x in at.calls] == ["101", "101"]
    assert all(x.context.mode == "observe" for x in (*at.calls, *itg.calls))
    assert all(x.context.principal_id == "owner-jason-identity" for x in (*at.calls, *itg.calls))
    assert set(x.context.capability for x in at.calls) == {
        "autotask.company.get", "autotask.contract.search",
    }


def test_company_name_lookup_is_targeted_and_bounded(adapters):
    catalog, at, itg = adapters
    assert catalog.search_companies("Example") == [101]
    assert at.calls[-1].context.client_id is None
    with pytest.raises(MsaMappingError, match="SEARCH_TERM_INVALID"):
        catalog.search_companies("a")


def test_itglue_name_search_uses_existing_read_connector(adapters):
    catalog, at, itg = adapters
    assert catalog.search_organizations("Example")[0]["org_id"] == "202"
    assert itg.calls[-1].context.capability == "it_glue.entity.query"
    assert itg.calls[-1].arguments["filters"] == {"name": "Example"}


def test_untrusted_service_reader_identity_rejected(adapters):
    catalog, at, itg = adapters
    catalog = ExistingItGlueMsaCatalog(
        autotask=at, itglue=itg,
        actor_identity="jason-autonomy-internal", policy=POLICY,
    )
    with pytest.raises(PermissionError, match="TRUSTED_ADMIN"):
        catalog.company(101)
    assert not at.calls


def test_incomplete_autotask_page_fails_without_silent_truncation(adapters):
    catalog, at, itg = adapters
    original = at.execute
    def truncated(request):
        res = original(request)
        if request.context.capability == "autotask.contract.search":
            return ConnectorResult(
                capability=res.capability, provider=res.provider,
                data={**res.data, "pageDetails": {"count": 3, "nextPageUrl": "https://provider.example/next"}},
            )
        return res
    at.execute = truncated
    with pytest.raises(MsaMappingError, match="PAGINATION_INCOMPLETE"):
        catalog.contracts(101)

def test_shared_runtime_catalog_uses_only_independent_existing_read_approles(tmp_path):
    from jason_runtime.itglue_msa_catalog import build_existing_itglue_msa_catalog
    from test_itglue_msa_mapping import POLICY
    files = [tmp_path / ("credential-" + str(i)) for i in range(4)]
    for f in files:
        f.write_text("synthetic")
    catalog = build_existing_itglue_msa_catalog(
        openbao_url="http://openbao:8200",
        transport=object(), audit=object(), policy=POLICY,
        reader_identity="svc-aot-existing-provider-read",
        autotask_role=files[0], autotask_secret=files[1],
        itglue_role=files[2], itglue_secret=files[3],
    )
    assert catalog.actor_identity == "svc-aot-existing-provider-read"
    assert set(catalog.autotask._secrets._mappings) == {"autotask.readonly"}
    assert set(catalog.itglue._secrets._mappings) == {"it_glue.readonly"}


def test_shared_runtime_catalog_denies_missing_or_reused_provider_credentials(tmp_path):
    from jason_runtime.itglue_msa_catalog import build_existing_itglue_msa_catalog
    from test_itglue_msa_mapping import POLICY
    import pytest
    paths = [tmp_path / ("credential-" + str(i)) for i in range(4)]
    for f in paths:
        f.write_text("synthetic")
    def build(paths):
        return build_existing_itglue_msa_catalog(
            openbao_url="http://openbao:8200",
            transport=object(), audit=object(), policy=POLICY,
            reader_identity="svc-aot-existing-provider-read",
            autotask_role=paths[0], autotask_secret=paths[1],
            itglue_role=paths[2], itglue_secret=paths[3],
        )
    with pytest.raises(PermissionError,match="APPROLE_REQUIRED"):
        build([paths[0], paths[1], paths[0], paths[1]])
    paths[3].unlink()
    with pytest.raises(PermissionError,match="APPROLE_REQUIRED"):
        build(paths)
