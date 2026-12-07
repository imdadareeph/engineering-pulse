from engineering_pulse.security.projection import project_finding_view, project_report_content


def _visible() -> set[str]:
    return {
        "repository:svc-orders",
        "repository:svc-notify",
        "repository:svc-payments",
        "jira_project:ENG",
        "confluence_page:PAGE-1",
    }


def test_inconsistent_metadata_drops_restricted_repo_and_version() -> None:
    view = project_finding_view(
        {
            "finding_type": "DEPENDENCY_VERSION_INCONSISTENT",
            "repository": "svc-payments",
            "title": "com.acme:billing-client versions disagree across repositories",
            "description": (
                "com.acme:billing-client is not on one version. "
                "Observed declarations: svc-notify=1.2.0, svc-orders=1.2.0, "
                "svc-payments=1.1.0, svc-vault=1.0.0."
            ),
            "metadata": {
                "coordinate": "com.acme:billing-client",
                "declarations": "svc-notify=1.2.0, svc-orders=1.2.0, svc-payments=1.1.0, svc-vault=1.0.0",
                "repositories": ["svc-notify", "svc-orders", "svc-payments", "svc-vault"],
                "jira_keys": ["ENG-201", "SEC-7"],
            },
            "evidence": [
                {"uri": "git://svc-orders/commit/abc", "source_type": "git", "resource_id": "abc", "revision": "abc"},
                {
                    "uri": "git://svc-vault/commit/hidden",
                    "source_type": "git",
                    "resource_id": "hidden",
                    "revision": "hidden",
                    "acl_resource_type": "repository",
                    "acl_resource_id": "svc-vault",
                },
            ],
        },
        _visible(),
        visible_jira={"ENG-201"},
    )
    assert view is not None
    blob = f"{view['description']} {view['metadata']}"
    assert "svc-vault" not in blob
    assert "1.0.0" not in blob
    assert view["metadata"]["repositories"] == ["svc-notify", "svc-orders", "svc-payments"]
    assert "svc-payments=1.1.0" in view["metadata"]["declarations"]
    assert view["correlation"]["jira_keys"] == ["ENG-201"]
    assert all("svc-vault" not in item["uri"] for item in view["evidence"])


def test_inconsistent_finding_is_dropped_when_only_the_restricted_version_remains() -> None:
    view = project_finding_view(
        {
            "finding_type": "DEPENDENCY_VERSION_INCONSISTENT",
            "repository": "svc-orders",
            "title": "com.acme:billing-client versions disagree across repositories",
            "description": (
                "com.acme:billing-client is not on one version. "
                "Observed declarations: svc-orders=1.2.0, svc-vault=1.0.0."
            ),
            "metadata": {
                "declarations": "svc-orders=1.2.0, svc-vault=1.0.0",
                "repositories": ["svc-orders", "svc-vault"],
            },
            "evidence": [
                {"uri": "git://svc-orders/commit/abc", "source_type": "git", "resource_id": "abc", "revision": "abc"},
            ],
        },
        _visible(),
    )
    assert view is None


def test_upgrade_description_is_rebuilt_without_hidden_repo_or_sha() -> None:
    vault_sha = "a" * 40
    orders_sha = "b" * 40
    view = project_finding_view(
        {
            "finding_type": "DEPENDENCY_UPGRADE_MISSED",
            "repository": "svc-payments",
            "title": "com.acme:billing-client upgrade to 1.2.0 missed by svc-payments",
            "description": (
                "com.acme:billing-client upgrade missed by svc-payments. "
                "svc-payments=1.1.0, still on the pre-upgrade release. "
                f"Upgraded to 1.2.0 in svc-notify, svc-orders, svc-vault. "
                f"Jira: ENG-201. Commits: {orders_sha}, {vault_sha}."
            ),
            "metadata": {
                "coordinate": "com.acme:billing-client",
                "current_version": "1.1.0",
                "upgraded_version": "1.2.0",
                "upgrade_repositories": ["svc-notify", "svc-orders", "svc-vault"],
                "repository_count": 4,
                "jira_keys": ["ENG-201", "SEC-7"],
                "commits": [orders_sha, vault_sha],
            },
            "evidence": [
                {
                    "uri": f"git://svc-orders/commit/{orders_sha}#upgrade-missed",
                    "source_type": "git",
                    "resource_id": orders_sha,
                    "revision": orders_sha,
                    "acl_resource_type": "repository",
                    "acl_resource_id": "svc-orders",
                },
                {
                    "uri": f"git://svc-vault/commit/{vault_sha}#upgrade-missed",
                    "source_type": "git",
                    "resource_id": vault_sha,
                    "revision": vault_sha,
                    "acl_resource_type": "repository",
                    "acl_resource_id": "svc-vault",
                },
            ],
        },
        _visible() | {"repository:svc-notify"},
        visible_jira={"ENG-201"},
    )
    assert view is not None
    blob = f"{view['description']} {view['metadata']} {view['evidence']}"
    assert "svc-vault" not in blob
    assert vault_sha not in blob
    assert "SEC-7" not in blob
    assert orders_sha in view["description"]
    assert view["metadata"]["upgrade_repositories"] == ["svc-notify", "svc-orders"]
    assert view["metadata"]["repository_count"] == 3
    assert view["correlation"]["jira_keys"] == ["ENG-201"]


def test_version_at_the_end_of_a_sentence_stays_out_of_the_version() -> None:
    view = project_finding_view(
        {
            "finding_type": "DEPENDENCY_VERSION_INCONSISTENT",
            "repository": "svc-payments",
            "title": "versions disagree",
            "description": (
                "com.acme:shared-lib is not on one version. "
                "Observed declarations: svc-orders=3.0.0, svc-payments=2.4.0."
            ),
            "metadata": {
                "declarations": "svc-orders=3.0.0, svc-payments=2.4.0.",
                "repositories": ["svc-orders", "svc-payments"],
            },
        },
        {"repository:svc-orders", "repository:svc-payments"},
    )
    assert view is not None
    assert view["metadata"]["declarations"] == "svc-orders=3.0.0, svc-payments=2.4.0"
    assert "2.4.0." not in view["metadata"]["declarations"]
    assert "svc-payments=2.4.0. This" in view["description"]


def test_empty_projection_clears_finding_counts_and_summary() -> None:
    content = project_report_content(
        {
            "report_type": "drift",
            "window": {"label": "30d"},
            "summary": "Drift in 30d: 1 DEPENDENCY_VERSION_INCONSISTENT.",
            "finding_counts": {"DEPENDENCY_VERSION_INCONSISTENT": 1},
            "findings": [
                {
                    "finding_type": "DEPENDENCY_VERSION_INCONSISTENT",
                    "repository": "svc-vault",
                    "title": "hidden",
                    "description": (
                        "com.acme:billing-client is not on one version. "
                        "Observed declarations: svc-vault=1.0.0, svc-orders=1.2.0."
                    ),
                    "metadata": {
                        "declarations": "svc-vault=1.0.0, svc-orders=1.2.0",
                        "repositories": ["svc-vault", "svc-orders"],
                    },
                }
            ],
        },
        {"repository:svc-orders"},
    )
    assert content["findings"] == []
    assert content["finding_counts"] == {}
    assert content["summary"] == "No drift findings are visible in 30d."
    assert "1 DEPENDENCY_VERSION_INCONSISTENT" not in content["summary"]


def test_cached_report_is_projected() -> None:
    content = project_report_content(
        {
            "summary": "Includes svc-vault in the narrative.",
            "findings": [
                {
                    "finding_type": "DEPENDENCY_UPGRADE_MISSED",
                    "repository": "svc-payments",
                    "title": "missed by svc-payments",
                    "description": "Upgraded in svc-orders and svc-vault.",
                    "metadata": {
                        "coordinate": "com.acme:billing-client",
                        "current_version": "1.1.0",
                        "upgraded_version": "1.2.0",
                        "upgrade_repositories": ["svc-orders", "svc-notify", "svc-vault"],
                        "repository_count": 4,
                        "jira_keys": ["ENG-201"],
                        "commits": ["abc"],
                        "confluence_pages": ["PAGE-1", "PAGE-2"],
                    },
                    "evidence": [
                        {
                            "uri": "git://svc-orders/commit/abc",
                            "source_type": "git",
                            "resource_id": "abc",
                            "revision": "abc",
                        }
                    ],
                }
            ],
            "evidence_references": ["git://svc-orders/commit/abc", "git://svc-vault/commit/hidden"],
        },
        _visible(),
        visible_jira={"ENG-201"},
        visible_pages={"PAGE-1"},
    )
    blob = str(content)
    assert "svc-vault" not in blob
    assert content["findings"][0]["metadata"]["upgrade_repositories"] == ["svc-orders", "svc-notify"]
    assert content["findings"][0]["metadata"]["repository_count"] == 3
    assert content["findings"][0]["correlation"]["confluence_pages"] == ["PAGE-1"]
    assert content["evidence_references"] == ["git://svc-orders/commit/abc"]
