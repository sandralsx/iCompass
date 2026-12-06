"""Sort the complete matching population using stored institution rankings."""

import re

from sqlalchemy import select

from .program_catalog import (
    CatalogRanking,
    CatalogUniversity,
    CatalogReferenceDetail,
    CatalogReference,
    university_name,
)


def school_key(name):
    return university_name(re.sub(r"^the\s+", "", name.strip(), flags=re.I))


def sort_programs(catalog, rows, system):
    if system == "default":
        return rows, None
    candidates = []
    with catalog.factory() as session:
        # University detail badges are already captured public data. Select only
        # identity metadata, never the large captured HTML/text or private records.
        details = session.execute(
            select(
                CatalogReferenceDetail.payload["groups"]["identity"],
                CatalogReferenceDetail.payload["source_url"].as_string(),
            )
            .join(CatalogReference, CatalogReference.id == CatalogReferenceDetail.id)
            .where(CatalogReference.kind == "university")
        )
        badge_system = "QS" if system == "qs" else r"U\.?S\.?\s*News"
        pattern = re.compile(
            rf"^\s*[=#]?\s*(\d+)(?:\s*[-–]\s*(\d+)|\+)?\s+{badge_system}\s+(\d{{4}})\s*$",
            re.I,
        )
        for identity, source in details:
            if not isinstance(identity, dict) or not identity.get("name"):
                continue
            for badge in identity.get("rankings", []):
                match = pattern.match(badge.get("text", ""))
                if not match:
                    continue
                low, high, year = match.groups()
                candidates.append(
                    (
                        identity["name"],
                        {
                            "rank": int(low),
                            "display": low + ("–" + high if high else ""),
                            "edition": int(year),
                            "source_url": source,
                        },
                    )
                )
        # Prefer the structured overall ranking import over a same-edition badge.
        ranking_system = "QS" if system == "qs" else "US News"
        for name, ranking in session.execute(
            select(CatalogUniversity.name, CatalogRanking)
            .join(CatalogRanking, CatalogRanking.university_id == CatalogUniversity.id)
            .where(CatalogRanking.system == ranking_system, CatalogRanking.scope == "overall")
        ):
            if ranking.rank_min is not None:
                candidates.append(
                    (
                        name,
                        {
                            "rank": ranking.rank_min,
                            "display": ranking.rank_display,
                            "edition": ranking.edition,
                            "source_url": "",
                        },
                    )
                )
    edition = max((item["edition"] for _, item in candidates), default=None)
    ranks = {school_key(name): item for name, item in candidates if item["edition"] == edition}
    for row in rows:
        row["ranking"] = ranks.get(school_key(row["data"]["university"]))
    rows.sort(
        key=lambda row: (
            row["ranking"]["rank"] if row["ranking"] else float("inf"),
            row["data"]["university"].strip().casefold(),
            row["data"]["title"].strip().casefold(),
            row["id"],
        )
    )
    return rows, edition
