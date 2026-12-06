"""Persistence and isolation checks for the reference-led workspace screens."""

from fastapi.testclient import TestClient
from .test_workflow import client as client, state, add, patch, program, app_for
from .session_helpers import prepare


def test_progress_dimensions_remain_independent_and_restore(client):
    state(client)
    app = app_for(client, program(client, "tracking"))
    response = patch(
        client,
        app,
        {
            "tracking": {
                "draft_status": "ready",
                "result": "offer",
                "decision": "lean_accept",
                "status_source": "Applicant recorded school notice",
                "recommendations_required": 3,
                "recommendations_received": 1,
            }
        },
    )
    assert response.status_code == 200, response.text
    saved = response.json()
    assert saved["data"]["status"] == "preparing"
    restored = next(a for a in state(client)["records"]["application"] if a["id"] == app["id"])
    assert restored["data"]["tracking"]["result"] == "offer"
    assert restored["data"]["tracking"]["recommendations_received"] == 1
    assert patch(client, app, {"status": "submitted"}).status_code == 409
    assert (
        patch(
            client,
            saved,
            {"tracking": {**saved["data"]["tracking"], "recommendations_received": 4}},
        ).status_code
        == 422
    )


def test_portal_documents_are_scoped_and_urls_validated(client):
    state(client)
    one = app_for(client, program(client, "one"))
    two = app_for(client, program(client, "two"))
    wrong = add(
        client,
        "document",
        {
            "title": "Other application SOP",
            "application_id": two["id"],
            "program_id": two["data"]["program_id"],
        },
    )
    assert (
        patch(client, one, {"tracking": {"selected_document_ids": [wrong["id"]]}}).status_code
        == 422
    )
    own = add(
        client,
        "document",
        {"title": "My SOP", "application_id": one["id"], "program_id": one["data"]["program_id"]},
    )
    response = patch(
        client,
        one,
        {
            "tracking": {
                "selected_document_ids": [own["id"]],
                "portal_url": "https://example.edu/graduate/apply",
                "checked_fields": ["documents"],
            }
        },
    )
    assert response.status_code == 200, response.text
    assert (
        patch(
            client, response.json(), {"tracking": {"portal_url": "javascript:alert(1)"}}
        ).status_code
        == 422
    )


def test_interview_source_and_answer_persistence(client):
    state(client)
    assert (
        client.post(
            "/api/v1/workflow/records",
            json={
                "kind": "interview",
                "data": {"question": "Motivation?", "source_type": "official"},
            },
        ).status_code
        == 422
    )
    item = add(
        client,
        "interview",
        {
            "question": "Tell me about a project.",
            "source_type": "applicant",
            "source_url": "https://example.edu/discussion",
            "cycle": "2027",
            "seconds": 90,
        },
    )
    response = patch(
        client,
        item,
        {"answer": "I improved the API and described my contribution.", "seconds": 120},
    )
    assert response.status_code == 200, response.text
    restored = next(q for q in state(client)["records"]["interview"] if q["id"] == item["id"])
    assert restored["data"]["answer"].startswith("I improved")
    assert restored["data"]["source_type"] == "applicant"
    assert patch(client, item, {"answer": "stale overwrite"}).status_code == 409
    assert patch(client, response.json(), {"seconds": 0}).status_code == 422


def test_new_records_and_navigation_keep_workspace_isolation(client):
    state(client)
    item = add(client, "interview", {"question": "Private practice notes"})
    for path in ["/portal", "/interview", "/progress"]:
        assert client.post("/api/v1/workflow/visit", json={"path": path}).status_code == 200
    with TestClient(client.app) as other:
        prepare(other)
        assert other.get("/api/v1/workflow/records/" + item["id"]).status_code == 404
        assert (
            other.patch(
                "/api/v1/workflow/records/" + item["id"],
                json={"revision": item["revision"], "data": {"answer": "cross workspace"}},
            ).status_code
            == 404
        )
