from __future__ import annotations

import json
import math

from civ_mcp.lua._query_lib import LUA_INT, LUA_JSON_ESC


def _finite_number(raw: str) -> float:
    value = float(raw)
    if not math.isfinite(value):
        raise ValueError("Native public report contains a non-finite number")
    return value


def parse_json_observation(rows: list[str], *, payload_key: str, payload_type: type) -> dict:
    values = [row.split("|", 1)[1] for row in rows if row.startswith("PUBLIC_REPORT|")]
    if len(values) != 1:
        return {"status": "unknown", "error": "Native public report unavailable", payload_key: None}
    value = json.loads(values[0], parse_float=_finite_number, parse_constant=_finite_number)
    if not isinstance(value, dict):
        raise ValueError("Native public report is not a JSON object")
    status, identity, fields = value.get("status"), value.get("identity"), value.get("unknown_fields")
    if (type(value.get("schema_version")) is not int or value["schema_version"] != 1
            or status not in ("ready", "partial", "unknown") or payload_key not in value
            or not isinstance(identity, dict) or not {"civilization", "seed", "player_id", "turn"} <= identity.keys()
            or not isinstance(fields, list) or any(not isinstance(f, str) for f in fields)):
        raise ValueError("Native public report is missing its version, status, identity or unknown-field list")
    payload = value[payload_key]
    if status == "unknown":
        if payload is not None or not isinstance(value.get("error"), str) or not value["error"]:
            raise ValueError("Native public report lacks an explanation for the unknown result")
    elif not isinstance(payload, payload_type):
        raise ValueError("Native public report is missing its section data")
    return value


def json_query_header(*, precise_numbers: bool = False) -> str:
    number = "string.format('%.17g',v)" if precise_numbers else "tostring(v)"
    return f"local function encodeQueryNumber(v) return {number} end\n{_LUA_JSON}{_WORLD_START}"


_LUA_JSON = LUA_JSON_ESC + r'''
local NULL={__null=true}; local escape=_jEsc
local function A(t) t=t or {}; t.__array=true; return t end
local function encode(v)
 if v==nil or v==NULL then return "null" end
 local k=type(v)
 if k=="boolean" then return v and "true" or "false" end
 if k=="number" then if v~=v or math.abs(v)==math.huge then return "null" end; return encodeQueryNumber(v) end
 if k=="string" then return '"'..escape(v)..'"' end
 if k~="table" then return "null" end
 local out={}
 if v.__array then for _,x in ipairs(v) do out[#out+1]=encode(x) end; return "["..table.concat(out,",").."]" end
 for key,x in pairs(v) do out[#out+1]=encode(tostring(key))..":"..encode(x) end
 table.sort(out); return "{"..table.concat(out,",").."}"
end
local unknown,seenUnknown=A(),{}
local function missing(label) if not seenUnknown[label] then unknown[#unknown+1]=label; seenUnknown[label]=true end; return NULL end
local function read(label,fn)
 local ok,v=pcall(fn)
 if not ok or v==nil or (type(v)=="number" and (v~=v or math.abs(v)==math.huge)) then return missing(label) end
 return v
end
'''

_WORLD_START = LUA_INT + r'''
local me,turn=Game.GetLocalPlayer(),Game.GetCurrentGameTurn()
local seed,civ=GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED"),PlayerConfigurations[me]:GetCivilizationTypeName()
local p,vis=Players[me],PlayersVisibility[me]
local function queryWorldKnown(pl,gt,gs,cv)
 return integer(pl) and pl>=0 and pl<=63 and integer(gt) and gt>=0 and integer(gs)
  and type(cv)=="string" and cv:match("^CIVILIZATION_[A-Z0-9_]+$")~=nil
end
local function queryWorldStable()
 if not queryWorldKnown(me,turn,seed,civ) then missing("world.identity"); return false end
 local ok,same=pcall(function() return Game.GetLocalPlayer()==me and Game.GetCurrentGameTurn()==turn
  and GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED")==seed and PlayerConfigurations[me]:GetCivilizationTypeName()==civ end)
 return ok and same
end
'''
