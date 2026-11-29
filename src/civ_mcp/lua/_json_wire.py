from __future__ import annotations

import json
import math

from civ_mcp.lua._helpers import SENTINEL
from civ_mcp.lua._query_lib import LUA_JSON_ESC


LUA_JSON = LUA_JSON_ESC + r'''
local NULL={}
local function A(t) t=t or {}; t.__array=true; return t end
local function encode(v)
 if v==nil or v==NULL then return "null" end
 local kind=type(v)
 if kind=="boolean" then return v and "true" or "false" end
 if kind=="number" then
  if v~=v or math.abs(v)==math.huge then return "null" end
  return string.format("%.17g",v)
 end
 if kind=="string" then return '"'.._jEsc(v)..'"' end
 if kind~="table" then return "null" end
 local out={}
 if v.__array then
  for i=1,#v do out[i]=encode(v[i]) end
  return "["..table.concat(out,",").."]"
 end
 for key,item in pairs(v) do out[#out+1]=encode(tostring(key))..":"..encode(item) end
 table.sort(out)
 return "{"..table.concat(out,",").."}"
end
local function rowSink()
 local rows=A()
 return rows,function(tag,...)
  local row=A({tag})
  for i=1,select("#",...) do
   local value=select(i,...)
   row[#row+1]=value==nil and NULL or value
  end
  rows[#rows+1]=row
 end
end
'''


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate native JSON field")
        result[key] = value
    return result


def _float(raw):
    value = float(raw)
    if not math.isfinite(value):
        raise ValueError("Native JSON contains a non-finite number")
    return value


def _integer(raw):
    _float(raw)
    return int(raw)


def loads(payload: str):
    return json.loads(payload, parse_float=_float, parse_int=_integer,
                      parse_constant=_float, object_pairs_hook=_object)


def decode_frame(lines: list[str], prefix: str):
    frames = [line for line in lines if line != SENTINEL]
    if len(frames) != 1 or not isinstance(frames[0], str) or not frames[0].startswith(prefix + "|"):
        raise ValueError(f"Expected one {prefix} JSON frame")
    return loads(frames[0].split("|", 1)[1])


def decode_rows(lines: list[str], prefix: str) -> list[list]:
    value = decode_frame(lines, prefix)
    if (type(value) is not dict or set(value) != {"schema_version", "rows"}
            or type(value["schema_version"]) is not int or value["schema_version"] != 1
            or type(value["rows"]) is not list
            or any(type(row) is not list or not row or type(row[0]) is not str for row in value["rows"])):
        raise ValueError(f"Malformed {prefix} row envelope")
    return value["rows"]


def valid_cells(values, schema: str) -> bool:
    if len(values) > len(schema):
        return False
    try:
        for value, kind in zip(values, schema):
            if kind == "s":
                if not isinstance(value, str):
                    return False
            elif kind in "nNi":
                if kind == "N" and (value is None or value == "unknown"):
                    continue
                if type(value) is bool or not math.isfinite(float(value)):
                    return False
                if kind == "i" and float(value) != math.floor(float(value)):
                    return False
            elif type(value) is not bool and value not in {"true", "false"} and not (
                    kind == "B" and (value is None or value == "unknown")):
                return False
    except (ValueError, TypeError, OverflowError):
        return False
    return True
