import pytest
from fastapi.testclient import TestClient

from app import advising
from app.main import create_app
from .session_helpers import prepare


@pytest.fixture
def client(tmp_path):
    app = create_app(f"sqlite:///{tmp_path / 'advising.db'}", seed=True)
    with TestClient(app) as client:
        prepare(client, account=True)
        yield client


def profile():
    value = advising.StandardProfile().model_dump()
    value["education"].update(
        university="Example University", major="Computer Science", gpa={"value": 3.6, "scale": 4}
    )
    value["language"].update(IELTS_status="has_value", IELTS=7.5, TOEFL_status="none")
    value["standardized_test"].update(GRE_status="unknown", GMAT_status="none")
    value["materials"].update(
        cv_status="prepared",
        transcript_status="not_prepared",
        degree_certificate_status="unknown",
        motivation_letter_status="not_prepared",
        portfolio_status="not_applicable",
        confirmed_recommenders=2,
    )
    return value


def test_profile_states_survive_round_trip_and_invalid_score_rejected(client):
    assert (
        client.patch(
            "/api/v1/advising/state",
            json={"standard_profile": profile(), "profile_status": "completed"},
        ).status_code
        == 200
    )
    state = client.get("/api/v1/advising/state").json()
    assert state["standard_profile"] == profile()
    assert state["standard_profile"]["language"]["TOEFL"] is None
    assert state["standard_profile"]["standardized_test"]["GRE_status"] == "unknown"
    invalid = profile()
    invalid["education"]["gpa"]["value"] = 5
    assert (
        client.patch("/api/v1/advising/state", json={"standard_profile": invalid}).status_code
        == 422
    )
    assert client.get("/api/v1/advising/state").json()["standard_profile"] == profile()


def test_legacy_profile_is_mapped_without_fabricating_unknown_fields(client):
    client.put(
        "/api/v1/profile",
        json={"undergraduate_major": "Physics", "gpa": 3.2, "gpa_scale": 4, "resume": "ready"},
    )
    data = client.get("/api/v1/advising/state").json()["standard_profile"]
    assert data["education"]["major"] == "Physics"
    assert data["education"]["university"] == ""
    assert data["materials"]["cv_status"] == "prepared"
    assert data["language"]["IELTS_status"] is None


def test_shortlist_validates_ids_and_preserves_intention(client):
    assert (
        client.patch("/api/v1/advising/state", json={"shortlist_ids": ["missing"]}).status_code
        == 422
    )
    assert (
        client.patch(
            "/api/v1/advising/state",
            json={
                "intention": {"major": "CS", "budget": 50},
                "shortlist_ids": ["cmu-mscs-fall-2027", "cmu-mscs-fall-2027"],
            },
        ).status_code
        == 200
    )
    state = client.get("/api/v1/advising/state").json()
    assert state["shortlist_ids"] == ["cmu-mscs-fall-2027"]
    assert state["intention"]["budget"] == 50


def test_advising_profile_and_intention_survive_app_restart(tmp_path):
    url = f"sqlite:///{tmp_path / 'persistent.db'}"
    with TestClient(create_app(url, seed=False)) as first:
        prepare(first)
        assert (
            first.patch(
                "/api/v1/advising/state",
                json={
                    "standard_profile": profile(),
                    "intention": {"major": "HCI", "countries": ["加拿大"]},
                },
            ).status_code
            == 200
        )
        cookies = dict(first.cookies)
    with TestClient(create_app(url, seed=False)) as second:
        second.cookies.update(cookies)
        prepare(second)
        saved = second.get("/api/v1/advising/state").json()
        assert saved["standard_profile"] == profile()
        assert saved["intention"]["countries"] == ["加拿大"]


def test_language_subscores_are_validated(client):
    invalid = profile()
    invalid["language"]["IELTS_subscores"]["writing"] = 10
    assert (
        client.patch("/api/v1/advising/state", json={"standard_profile": invalid}).status_code
        == 422
    )


def test_changing_intake_clears_only_incompatible_shortlist_not_programs(client):
    client.patch("/api/v1/advising/state", json={"shortlist_ids": ["cmu-mscs-fall-2027"]})
    saved = client.patch(
        "/api/v1/advising/state", json={"intention": {"major": "CS", "entry_year": 2028}}
    ).json()
    assert saved["shortlist_ids"] == []
    assert client.get("/api/v1/programs/cmu-mscs-fall-2027").status_code == 200
