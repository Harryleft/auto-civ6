from __future__ import annotations

import math
import re

from civ_mcp.lua._helpers import SENTINEL

_BOOL = {"true": True, "false": False}


def to_bool(s: str | None) -> bool | None:
    return _BOOL.get(s) if s is not None else None


def to_float(s: str, *, nonneg: bool = False) -> float | None:
    try:
        v = float(s)
        return v if math.isfinite(v) and (not nonneg or v >= 0) else None
    except (ValueError, TypeError):
        return None


def to_int(s: str, default: int | None = None, *, lo: int | None = None, hi: int | None = None) -> int | None:
    try:
        v = int(s)
    except (ValueError, TypeError):
        return default
    if (lo is not None and v < lo) or (hi is not None and v > hi):
        return default
    return v


def is_digits(s: str) -> bool:
    return s.isascii() and s.isdigit()


def split_xy(s: str) -> tuple[int, int]:
    a, b = s.split(",")
    return int(a), int(b)


def split_pair(s: str, sep: str = "/") -> tuple[int, int]:
    if sep in s:
        a, b = s.split(sep, 1)
        return int(a), int(b)
    return 0, 0


def split_list(s: str, sep: str = ";") -> list[str]:
    return [x for x in s.split(sep) if x] if s else []


def part(parts: list[str], idx: int, default: str = "") -> str:
    return parts[idx] if len(parts) > idx else default


def opt_str(s: str, empty: tuple[str, ...] = ("", "none", "None", "NONE", "?")) -> str | None:
    return None if s in empty else s


def check_id(val: str, prefix: str, msg: str) -> None:
    if not isinstance(val, str) or not re.fullmatch(rf"{prefix}[A-Z0-9_]+", val):
        raise ValueError(msg)


def end_lua(code: str) -> str:
    return f'{code}\nprint("{SENTINEL}")\n'


# Shared compact Lua kernels (Lua 5.1 compatible, minimal local slots)
LUA_INT = 'local function integer(v) return type(v)=="number" and v==v and math.abs(v)<math.huge and v==math.floor(v) end\n'
LUA_FINITE_NN = 'local function finiteNonnegative(v) return type(v)=="number" and v==v and v>=0 and v<math.huge end\n'
LUA_READ_SAFE = 'local function observed(fn) local ok,v=pcall(fn); if ok then return v end end\n'
LUA_PLAYER_SCOPE = (
    'local function currentScope() local me=Game.GetLocalPlayer(); local seed=GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED"); '
    'local civ=PlayerConfigurations[me]:GetCivilizationTypeName(); '
    'if type(me)~="number" or me<0 or type(seed)~="number" or type(civ)~="string" then error("world unknown") end; '
    'return tostring(me).."|"..civ.."|"..tostring(seed) end\n'
)
LUA_LOCALIZED = (
    'local function localized(value) if type(value)~="string" or value=="" then return nil end; '
    'local valid,text=pcall(Locale.Lookup,value); if not valid or type(text)~="string" then return nil end; '
    'if text:match("^LOC_") then return nil end; return text end\n'
)
LUA_TOKEN_RECEIPT = 'local function receiptToken(receipt,token) if receipt and receipt.token==token then return receipt end end\n'
LUA_TRADE_EXIT = '''if type(OnRefuseDeal)~="function" then print("TRADE_EXIT|NOT_SUBMITTED"); return end
receipt.exitEntered=true
-- No EQUALIZE/PROPOSED
OnRefuseDeal()
receipt.exitReturned=true
print("TRADE_EXIT|REQUESTED")
'''
LUA_BOOL_FIELD = (
    'local function bool(fn) local ok,v=pcall(fn); if ok and type(v)=="boolean" then return v end end\n'
    'local function field(v) return v==nil and "?" or tostring(v) end\n'
)
LUA_WIRE_PCT = (
    'local function _escPct(v) return tostring(v):gsub("%%","%%25"):gsub("|","%%7C"):gsub("\\r","%%0D"):gsub("\\n","%%0A") end\n'
    'local function _wirePct(v,nilMark) if v==nil then return nilMark end; if type(v)=="number" then return string.format("%.17g",v) end; return _escPct(v) end\n'
)
LUA_JSON_ESC = (
    'local function _jEsc(s) s=s:gsub("\\\\","\\\\\\\\"):gsub(\'"\',\'\\\\"\'):gsub("\\n","\\\\n"):gsub("\\r","\\\\r"):gsub("\\t","\\\\t")'
    '; return s:gsub("[%z\\1-\\31]",function(c) return string.format("\\\\u%04x",string.byte(c)) end) end\n'
)
LUA_CS_TYPES = (
    'local csTypeMap={LEADER_MINOR_CIV_SCIENTIFIC="Scientific",LEADER_MINOR_CIV_CULTURAL="Cultural",'
    'LEADER_MINOR_CIV_MILITARISTIC="Militaristic",LEADER_MINOR_CIV_RELIGIOUS="Religious",'
    'LEADER_MINOR_CIV_TRADE="Trade",LEADER_MINOR_CIV_INDUSTRIAL="Industrial"}\n'
)
LUA_CIV_IDS = (
    'local function _civIds(cfg) local ct,lt="",""; '
    'pcall(function() local v=cfg:GetCivilizationTypeName(); if type(v)=="string" and v:match("^CIVILIZATION_[A-Z0-9_]+$") then ct=v end end); '
    'pcall(function() local v=cfg:GetLeaderTypeName(); if type(v)=="string" and v:match("^LEADER_[A-Z0-9_]+$") then lt=v end end); '
    'return ct,lt end\n'
)
LUA_DENSE_LEN = (
    'local function _denseLen(t) if type(t)~="table" then return nil end; local n=0; '
    'for k in pairs(t) do if type(k)~="number" or k<1 or k>=math.huge or k~=math.floor(k) then return nil end; n=n+1 end; '
    'for i=1,n do if t[i]==nil then return nil end end; return n end\n'
)
LUA_CITY_CENTER = (
    'local function _cityCenter(city) local cc=GameInfo.Districts["DISTRICT_CITY_CENTER"]; '
    'if not cc then return nil end; for _,d in city:GetDistricts():Members() do if d:GetType()==cc.Index then return d end end end\n'
)
LUA_CLEAN_BAR = 'local function _cleanBar(s) return tostring(s or ""):gsub("|","/"):gsub("[\\r\\n]"," ") end\n'
