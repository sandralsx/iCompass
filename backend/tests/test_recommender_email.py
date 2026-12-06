"""A recommender cannot be added through the form or agent without an email."""

import pytest
from .test_advisor_selection import client as client, state
from fastapi import HTTPException
from app.workflow_agent_tools import workspace_edit


@pytest.mark.parametrize("email", [None, "", "   ", "invalid", "name@"])
def test_creation_requires_valid_email(client, email):
    data = {"name": "Teacher", "relationship": "Course instructor"}
    if email is not None:
        data["email"] = email
    response = client.post("/api/v1/workflow/records", json={"kind": "recommender", "data": data})
    assert response.status_code == 422
    assert "邮箱" in response.json()["detail"]
    assert not state(client)["records"].get("recommender")


def test_creation_trims_email_and_allows_status_updates(client):
    response = client.post(
        "/api/v1/workflow/records",
        json={
            "kind": "recommender",
            "data": {
                "name": "Teacher",
                "email": " teacher@example.edu ",
                "relationship": "Course instructor",
            },
        },
    )
    assert response.status_code == 200, response.text
    row = response.json()
    assert row["data"]["email"] == "teacher@example.edu"
    updated = client.patch(
        "/api/v1/workflow/records/" + row["id"],
        json={
            "revision": row["revision"],
            "data": {"contact_status": "contacted"},
        },
    )
    assert updated.status_code == 200
    assert updated.json()["data"]["email"] == "teacher@example.edu"


def test_agent_cannot_add_recommender_without_email(client):
    workspace = client.get("/api/v1/auth/session").json()["workspace_id"]
    factory = client.app.state.identities.workspace_factory(workspace)
    with factory() as session, pytest.raises(HTTPException) as error:
        workspace_edit(
            session, "save_recommender", {"changes": {"name": "王老师"}}, "请添加王老师为推荐人"
        )
    assert error.value.status_code == 422 and "邮箱" in error.value.detail
    assert not state(client)["records"].get("recommender")
