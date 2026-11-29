from __future__ import annotations

import json
import math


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
    status = value.get("status")
    identity, fields = value.get("identity"), value.get("unknown_fields")
    if (type(value.get("schema_version")) is not int or value["schema_version"] != 1
            or status not in ("ready", "partial", "unknown") or payload_key not in value
            or not isinstance(identity, dict) or not {"civilization", "seed", "player_id", "turn"} <= identity.keys()
            or not isinstance(fields, list) or any(not isinstance(field, str) for field in fields)):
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
    return "local function encodeQueryNumber(v)return " + number + " end\n" + _LUA_JSON + _WORLD_START


_LUA_JSON = r'''
local NULL={__null=true}
local function A(t) t=t or {};t.__array=true;return t end
local function escape(s)
 s=s:gsub("\\","\\\\"):gsub('"','\\"'):gsub("\n","\\n"):gsub("\r","\\r"):gsub("\t","\\t")
 return s:gsub("[%z\1-\31]",function(c)return string.format("\\u%04x",string.byte(c))end)
end
local function encode(v)
 if v==nil or v==NULL then return "null" end
 local k=type(v)
 if k=="boolean" then return v and "true" or "false" end
 if k=="number" then if v~=v or math.abs(v)==math.huge then return "null" end;return encodeQueryNumber(v) end
 if k=="string" then return '"'..escape(v)..'"' end
 if k~="table" then return "null" end
 local out={}
 if v.__array then for _,x in ipairs(v)do out[#out+1]=encode(x)end;return "["..table.concat(out,",").."]" end
 for key,x in pairs(v)do out[#out+1]=encode(tostring(key))..":"..encode(x)end
 table.sort(out);return "{"..table.concat(out,",").."}"
end
local unknown=A();local seenUnknown={}
local function missing(label)
 if not seenUnknown[label]then unknown[#unknown+1]=label;seenUnknown[label]=true end
 return NULL
end
local function read(label,fn)
 local ok,v=pcall(fn)
 if not ok or v==nil or (type(v)=="number" and (v~=v or math.abs(v)==math.huge)) then return missing(label) end
 return v
end
'''

_WORLD_START = r'''
local me=Game.GetLocalPlayer();local turn=Game.GetCurrentGameTurn()
local seed=GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED")
local civ=PlayerConfigurations[me]:GetCivilizationTypeName()
local p=Players[me];local vis=PlayersVisibility[me]
local function queryWorldKnown(player,gameTurn,gameSeed,civilization)
 local function integer(value)
  return type(value)=='number'and value==value and math.abs(value)<math.huge and value==math.floor(value)
 end
 return integer(player)and player>=0 and player<=63 and integer(gameTurn)and gameTurn>=0
  and integer(gameSeed)and type(civilization)=='string'and civilization:match('^CIVILIZATION_[A-Z0-9_]+$')~=nil
end
local function queryWorldStable()
 if not queryWorldKnown(me,turn,seed,civ)then missing('world.identity');return false end
 local ok,same=pcall(function()
  return Game.GetLocalPlayer()==me and Game.GetCurrentGameTurn()==turn
   and GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED")==seed
   and PlayerConfigurations[me]:GetCivilizationTypeName()==civ
 end)
 return ok and same
end
'''
