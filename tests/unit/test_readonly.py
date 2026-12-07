import httpx
import pytest

from engineering_pulse.security.readonly import ReadOnlyHttpClient, ReadOnlyViolation


def test_writes_are_refused_and_search_post_is_allowed() -> None:
    seen: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path))
        return httpx.Response(200, json={"ok": True})

    client = ReadOnlyHttpClient(
        token_provider=lambda: "pulse-test-token-do-not-log",
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(ReadOnlyViolation):
        client.request("DELETE", "https://jira.example/rest/api/2/issue/ENG-1")
    with pytest.raises(ReadOnlyViolation):
        client.request("POST", "https://jira.example/rest/api/2/issue")
    with pytest.raises(ReadOnlyViolation):
        client.request("PUT", "https://jira.example/rest/api/2/issue/ENG-1")
    response = client.request("POST", "https://jira.example/rest/api/3/search/jql", json={"jql": "project=ENG"})
    assert response.status_code == 200
    assert seen == [("POST", "/rest/api/3/search/jql")]
    assert "pulse-test-token-do-not-log" not in str(seen)
    client.close()
