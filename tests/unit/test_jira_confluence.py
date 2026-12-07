import json
from pathlib import Path

import httpx

from engineering_pulse.connectors.confluence import api_root, normalize_page
from engineering_pulse.connectors.jira import JiraClient, deployment_prefix, normalize_issue, search_request

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def test_cloud_and_datacenter_paths_differ() -> None:
    assert deployment_prefix("cloud") == "/rest/api/3"
    assert deployment_prefix("datacenter") == "/rest/api/2"
    method, url, body = search_request("cloud", "https://example.atlassian.net", "project=ENG", page_token=None, start_at=0)
    assert method == "POST"
    assert url.endswith("/rest/api/3/search/jql")
    assert body["jql"] == "project=ENG"
    method, url, body = search_request("datacenter", "https://jira.internal", "project=ENG", page_token=None, start_at=20)
    assert method == "GET"
    assert "/rest/api/2/search?" in url
    assert "startAt=20" in url
    assert body == {}
    assert api_root("https://example.atlassian.net", "cloud").endswith("/wiki/rest/api")
    assert api_root("https://confluence.internal", "datacenter").endswith("/rest/api")


def test_cloud_search_paginates_and_reads_adf() -> None:
    pages = {
        "/rest/api/3/search/jql": [
            json.loads((FIXTURES / "jira/recorded/cloud_page_1.json").read_text()),
            json.loads((FIXTURES / "jira/recorded/cloud_page_2.json").read_text()),
        ]
    }
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        payload = pages[request.url.path].pop(0)
        return httpx.Response(200, json=payload)

    client = JiraClient(
        base_url="https://example.atlassian.net",
        deployment="cloud",
        token_provider=lambda: "token",
        transport=httpx.MockTransport(handler),
    )
    issues = client.search("project = ENG")
    client.close()
    assert [issue.key for issue in issues] == ["ENG-1", "ENG-2"]
    assert issues[0].description == "Cloud description"
    assert calls == ["/rest/api/3/search/jql", "/rest/api/3/search/jql"]


def test_datacenter_payload_normalizes() -> None:
    payload = json.loads((FIXTURES / "jira/recorded/dc_search.json").read_text())
    issue = normalize_issue(payload["issues"][0])
    assert issue.key == "ENG-9"
    assert issue.description.startswith("Stored as a string")


def test_confluence_page_normalizes_restrictions_and_history() -> None:
    raw = json.loads((FIXTURES / "confluence/pages.json").read_text())["pages"][0]
    page = normalize_page(raw)
    assert page.page_id == "12345"
    assert "engineering" in page.read_groups
    assert {revision.version for revision in page.revisions} >= {3, 4}
    assert "shared-library 2.4" in page.body
