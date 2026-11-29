import json


def frame(rows):
    return ["CITY_JSON|" + json.dumps({"schema_version": 1, "rows": rows})]


def city_row(city_id=65536, name="Kish"):
    return [
        "CITY", city_id, name, 10, 20, 4, 5.5, 6.5, 7.5, 8.5, 9.5, 10.5,
        11.5, 12, 13, "BUILDING_GRANARY", 14, 15, 16, 17, 18, 19,
        ["UNIT_ARCHER@1,2(20hp)"], ["DISTRICT_CAMPUS"], ["DISTRICT_CAMPUS@1,2"],
        20.5, 21.5, 22.5, 23, 24.5, 25.5, 26, ["BUILDING_GRANARY"], "UNIT_WARRIOR",
    ]
