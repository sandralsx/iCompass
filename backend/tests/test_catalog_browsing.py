"""Full-population counts, ranking order and stable pages for exploration."""

from app.program_catalog import CatalogReferenceDetail, CatalogRanking, CatalogUniversity
from .test_program_catalog import client as client, preference


def reference(catalog, ident, university, title, country="US"):
    catalog.put_reference(
        "program-" + ident,
        "program",
        {
            "id": ident,
            "title": title,
            "university": university,
            "country": country,
            "source_url": "https://example.org/" + ident,
            "imported_at": "2026-10-23",
        },
    )


def ranking(catalog, ident, name, rank, year=2027, scope="overall"):
    with catalog.factory() as session:
        if not session.get(CatalogUniversity, ident):
            session.add(CatalogUniversity(id=ident, name=name, country="US", domain=""))
            session.flush()
        session.add(
            CatalogRanking(
                id=f"{ident}-{year}-{scope}",
                university_id=ident,
                edition=year,
                system="QS",
                scope=scope,
                subject="",
                rank_display=str(rank),
                rank_min=rank,
                rank_max=rank,
                source_file="fixture",
                status="imported_needs_review",
            )
        )
        session.commit()


def test_total_and_ranking_apply_before_pagination_and_dedup(client):
    catalog = client.app.state.catalog
    for i in range(65):
        reference(catalog, f"page-{i:02}", f"School {i:02}", "Pagination Finance")
    # Rank one occurs beyond the old 40-reference cutoff.
    ranking(catalog, "last", "School 64", 1)
    ranking(catalog, "first", "School 00", 2)
    reference(catalog, "duplicate", "School 64", "Pagination Finance")
    reference(catalog, "excluded", "Excluded School", "Pagination Finance", "GB")
    reference(catalog, "other-direction", "Other School", "Pagination Physics")
    preference(client, countries=["US"], directions=["finance"])
    params = {"q": "Pagination", "sort": "qs", "reference_limit": 40}
    first = client.get("/api/v1/workflow/catalog/programs", params=params).json()
    assert first["total"] == 65 and len(first["programs"]) == 40
    assert first["reference_more"] is True
    assert [r["data"]["university"] for r in first["programs"][:2]] == ["School 64", "School 00"]
    second = client.get("/api/v1/workflow/catalog/programs", params={**params, "offset": 40}).json()
    assert second["total"] == 65 and len(second["programs"]) == 25
    assert second["reference_more"] is False
    assert len({r["id"] for r in first["programs"] + second["programs"]}) == 65
    narrow = client.get(
        "/api/v1/workflow/catalog/programs", params={**params, "q": "School 64"}
    ).json()
    assert narrow["total"] == 1


def test_ties_use_school_then_project_names_and_missing_rank_last(client):
    catalog = client.app.state.catalog
    for ident, school, title in [
        ("a", "Zulu University", "Sorting Alpha"),
        ("b", "Beta University", "Sorting Zulu"),
        ("c", "Beta University", "Sorting Alpha"),
        ("d", "Alpha Unranked", "Sorting Alpha"),
        ("e", "Old Rank", "Sorting Alpha"),
    ]:
        reference(catalog, ident, school, title)
    ranking(catalog, "zulu", "Zulu University", 5)
    ranking(catalog, "beta", "Beta University", 5)
    ranking(catalog, "old", "Old Rank", 1, year=2026)
    ranking(catalog, "unranked", "Alpha Unranked", 1, scope="subject")
    result = client.get("/api/v1/workflow/catalog/programs?q=Sorting&sort=qs").json()
    assert result["ranking_edition"] == 2027
    assert [r["id"].removeprefix("catalog-reference-program-") for r in result["programs"]] == [
        "c",
        "b",
        "a",
        "d",
        "e",
    ]
    assert result["programs"][-1]["ranking"] is None


def test_usnews_uses_stored_badges_and_does_not_reuse_qs(client):
    catalog = client.app.state.catalog
    reference(catalog, "a", "Alpha University", "Badge Program")
    reference(catalog, "b", "Beta University", "Badge Program")
    ranking(catalog, "alpha", "Alpha University", 1)
    catalog.put_reference("university-beta", "university", {"university": "The Beta University"})
    with catalog.factory() as session:
        session.add(
            CatalogReferenceDetail(
                id="university-beta",
                capture_id="fixture",
                checked_at="2026-10-23",
                payload={
                    "kind": "university",
                    "source_url": "https://example.org/beta",
                    "groups": {
                        "identity": {
                            "name": "The Beta University",
                            "rankings": [
                                {"text": "3 U.S. News 2027"},
                                {"text": "99 QS 2027"},
                            ],
                        }
                    },
                },
            )
        )
        session.commit()
    result = client.get("/api/v1/workflow/catalog/programs?q=Badge&sort=usnews").json()
    assert result["programs"][0]["data"]["university"] == "Beta University"
    assert result["programs"][0]["ranking"]["rank"] == 3
    assert result["programs"][1]["ranking"] is None
    assert client.get("/api/v1/workflow/catalog/programs?sort=invalid").status_code == 422
