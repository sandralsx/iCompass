"""One filtered population for browsing and explicit library searches."""

from .workflow_store import records, dump
from .program_catalog import canonical, program_data, matches
from .source_import import reference_preview


def known_hard_mismatch(data, p):
    fields = {**data.get("fields", {}), **data.get("manual_checks", {})}
    fields = {k: v for k, v in fields.items() if v.get("status") != "conflict"}
    hard = p.get("hard", [])
    if (
        "cities" in hard
        and p.get("cities")
        and data.get("city")
        and not any(c.casefold() in data["city"].casefold() for c in p["cities"])
    ):
        return True
    duration = fields.get("duration", {}).get("value")
    months = duration.get("months") if isinstance(duration, dict) else None
    if (
        "duration" in hard
        and isinstance(months, (int, float))
        and (
            (p.get("duration_min_months") and months < p["duration_min_months"])
            or (p.get("duration_max_months") and months > p["duration_max_months"])
        )
    ):
        return True
    fee = fields.get("tuition", {}).get("value")
    budget = p.get("budget", {})
    if (
        "budget" in hard
        and budget.get("amount")
        and isinstance(fee, dict)
        and fee.get("currency") == budget.get("currency")
        and fee.get("basis") == budget.get("basis")
    ):
        if isinstance(fee.get("amount"), (int, float)) and fee["amount"] > budget["amount"]:
            return True
    for key in ("study_mode", "attendance"):
        raw = fields.get(key, {}).get("value")
        if (
            key in hard
            and p.get(key, "any") != "any"
            and isinstance(raw, str)
            and raw.lower().replace("-", "_").replace(" ", "_") != p[key]
        ):
            return True
    return False


def library_rows(session, catalog, preferences, q="", limit=40, university=""):
    owned = {canonical(r.data["official_url"]): r for r in records(session, "program")}
    rows = []
    urls = set()
    names = set()

    def accept(row):
        data = row["data"]
        if known_hard_mismatch(data, preferences):
            return
        if university and university.casefold() not in data["university"].casefold():
            return
        url = canonical(data["official_url"])
        name = (data["university"].casefold(), data["title"].casefold())
        if url in urls or name in names:
            return
        urls.add(url)
        names.add(name)
        rows.append(row)

    for entry in catalog.list(preferences, q):
        data = program_data(entry)
        prior = owned.get(canonical(entry["official_url"]))
        accept(
            {**dump(prior), "data": {**prior.data, "catalog_info": data["catalog_info"]}}
            if prior
            else {
                "id": "catalog-" + entry["id"],
                "kind": "program",
                "revision": 1,
                "data": data,
                "created_at": entry["checked_at"],
                "updated_at": entry["checked_at"],
            }
        )
    for row in owned.values():
        if matches(row.data, preferences, q):
            accept(dump(row))
    # Apply the school predicate BEFORE the limit, never to an arbitrary first page.
    refs = catalog.references(
        preferences, q, limit=limit + 1 if limit is not None else None, university=university
    )
    for entry in refs[:limit]:
        accept(
            {
                "id": "catalog-reference-program-" + entry["id"],
                "kind": "program",
                "revision": 1,
                "data": reference_preview(entry),
                "created_at": entry["imported_at"],
                "updated_at": entry.get("details_checked_at", entry["imported_at"]),
            }
        )
    return rows, limit is not None and len(refs) > limit
