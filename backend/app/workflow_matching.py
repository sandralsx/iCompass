"""Conservative hard preference checks; unknown values never become a failure."""


def preference_checks(program, preferences):
    p = program.data
    cells = {**p.get("fields", {}), **p.get("manual_checks", {})}
    hard = set(preferences.get("hard", []))
    failures = []
    unknown = []
    if (
        preferences.get("excluded_countries")
        and p.get("country") in preferences["excluded_countries"]
    ):
        failures.append("位于用户排除地区")
    if "countries" in hard and preferences.get("countries"):
        if not p.get("country"):
            unknown.append("地区待核对")
        elif p["country"] not in preferences["countries"]:
            failures.append("地区硬条件不符")
    if "cities" in hard and preferences.get("cities"):
        if not p.get("city"):
            unknown.append("城市待核对")
        elif not any(c.casefold() in p["city"].casefold() for c in preferences["cities"]):
            failures.append("城市硬条件不符")
    if "duration" in hard:
        cell = cells.get("duration", {})
        v = cell.get("value")
        months = (
            v.get("months") if isinstance(v, dict) and cell.get("status") == "reviewed" else None
        )
        if not isinstance(months, (int, float)):
            unknown.append("真实学制月数待核对")
        elif (
            preferences.get("duration_min_months") and months < preferences["duration_min_months"]
        ) or (
            preferences.get("duration_max_months") and months > preferences["duration_max_months"]
        ):
            failures.append("学制硬条件不符")
    if "budget" in hard and preferences.get("budget", {}).get("amount"):
        budget = preferences["budget"]
        cell = cells.get("tuition", {})
        cost = cell.get("value")
        if (
            not isinstance(cost, dict)
            or cell.get("status") != "reviewed"
            or cost.get("currency") != budget["currency"]
            or cost.get("basis") != budget["basis"]
            or not isinstance(cost.get("amount"), (int, float))
        ):
            unknown.append("费用口径/币种不可比或未核对")
        elif cost["amount"] > budget["amount"]:
            failures.append("同币种同口径预算超出")
    for key in ("study_mode", "attendance"):
        if key in hard and preferences.get(key) != "any":
            cell = cells.get(key, {})
            value = cell.get("value")
            if not isinstance(value, str) or cell.get("status") != "reviewed":
                unknown.append(key + " 待核对")
            elif value.lower().replace("-", "_").replace(" ", "_") != preferences[key]:
                failures.append(key + " 硬条件不符")
    return {"hard_mismatches": failures, "unknown_constraints": unknown}
