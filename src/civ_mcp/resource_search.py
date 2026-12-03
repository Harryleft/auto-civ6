from civ_mcp._runtime_helpers import dumps_json

_CLASSES = {"RESOURCECLASS_BONUS": "B", "RESOURCECLASS_LUXURY": "L", "RESOURCECLASS_STRATEGIC": "S", "RESOURCECLASS_ARTIFACT": "A"}
_ACTORS = {"UNIT_BUILDER": "B", "UNIT_ARCHAEOLOGIST": "A"}
_FIELDS = (("owner_id", "owner"), ("visible_now", "visible"), ("improvement_type", "facility"), ("pillaged", "pillaged"), ("work_unit", "actor"), ("details_status", "details"))
_KNOWN = {"x", "y", "type", "name", "class", "scope", *(k for k, _ in _FIELDS)}


def brief(result, *, search_kind="resource", query="", limit=50, offset=0):
    out = {k: v for k, v in result.items() if k != "data"}
    data = result.get("data") or {}
    rows = data.get("locations")
    lines = [
        "Class B=RESOURCECLASS_BONUS, L=RESOURCECLASS_LUXURY, S=RESOURCECLASS_STRATEGIC, A=RESOURCECLASS_ARTIFACT.",
        "Actor B=UNIT_BUILDER, A=UNIT_ARCHAEOLOGIST; type only, eligibility unverified. ?=unknown. Owner -1=unclaimed, other numbers=player IDs.",
    ]
    scopes = list(dict.fromkeys(row.get("scope") for row in (rows or [])))
    lines.extend(f'Row scope S{i}: {v if v is not None else "unknown"}' for i, v in enumerate(scopes, 1))
    val = lambda v: "?" if v is None else ("yes" if v else "no") if type(v) is bool else str(v)
    for row in rows or []:
        prefix = f"({val(row.get('x'))},{val(row.get('y'))}) {val(row.get('type'))} {val(row.get('name'))}"
        if "class" in row: prefix += f" [{val(_CLASSES.get(row.get('class'), row.get('class')))}]"
        details = [f"{lbl}={val(_ACTORS.get(row[k], row[k]) if k == 'work_unit' else row[k])}" for k, lbl in _FIELDS if k in row]
        if len(scopes) > 1: details.append(f"scope=S{scopes.index(row.get('scope')) + 1}")
        extra = {k: v for k, v in row.items() if k not in _KNOWN}
        if extra: details.append("extra=" + dumps_json(extra, compact=True))
        lines.append(prefix + "; " + "; ".join(details))
    if rows is None: lines.append("Native locations unknown; no complete absence established.")
    elif not rows: lines.append("No locations in this page; inspect total/offset and unknown_fields.")
    out.update(view="brief", shown=len(rows) if rows is not None else None, scope=data.get("scope"), report="\n".join(lines),
               expand=dict(command="map search", search_kind=search_kind, query=query, limit=limit, offset=offset, view="structured"))
    if extra := {k: v for k, v in data.items() if k not in ("locations", "scope")}:
        out["data_extra"] = extra
    return out
