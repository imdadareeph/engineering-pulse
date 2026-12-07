from engineering_pulse.ingestion.dependencies import project_inconsistency


def test_hidden_repo_is_removed_and_counted_as_three() -> None:
    description = (
        "com.acme:billing-client is not on one version. "
        "Observed declarations: svc-notify=1.2.0, svc-orders=1.2.0, svc-payments=1.1.0, svc-vault=1.0.0. "
        "This is a verified comparison of parsed build files."
    )
    visible = {"svc-orders", "svc-notify", "svc-payments"}
    projected = project_inconsistency(description, visible)
    assert projected is not None
    assert projected.count("=") == 3
    assert "svc-vault" not in projected
    assert "1.0.0" not in projected
    assert "svc-payments=1.1.0" in projected
    assert "svc-orders=1.2.0" in projected


def test_version_at_the_end_of_a_sentence_does_not_include_the_period() -> None:
    description = (
        "com.acme:shared-lib is not on one version. "
        "Observed declarations: svc-orders=3.0.0, svc-payments=2.4.0."
    )
    projected = project_inconsistency(description, {"svc-orders", "svc-payments"})
    assert projected is not None
    assert "svc-payments=2.4.0. This" in projected
    assert "2.4.0.." not in projected


def test_restricted_only_difference_is_omitted() -> None:
    description = (
        "com.acme:billing-client is not on one version. "
        "Observed declarations: svc-orders=1.2.0, svc-vault=1.0.0."
    )
    assert project_inconsistency(description, {"svc-orders"}) is None
