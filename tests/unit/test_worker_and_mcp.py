from engineering_pulse.mcp_server import TOOLS, handle
from engineering_pulse.worker import build_scheduler


def test_mcp_exposes_only_list_read_and_search() -> None:
    response = handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    names = [tool["name"] for tool in response["result"]["tools"]]
    assert names == [tool["name"] for tool in TOOLS]
    assert names == [
        "list_events",
        "read_event",
        "search_events",
        "list_findings",
        "list_reports",
        "read_report",
    ]
    refused = handle(
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "delete_issue", "arguments": {}}}
    )
    assert "error" in refused


def test_scheduler_registers_sync_and_access_resync() -> None:
    scheduler = build_scheduler()
    jobs = {job.id for job in scheduler.get_jobs()}
    assert jobs == {"sync", "acl_resync"}
