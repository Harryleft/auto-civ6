from importlib import import_module as _import

_SUBMODULES = (
    "pillage", "espionage", "cities", "diplomacy", "congress", "economy",
    "great_people", "policies", "choices", "governors", "governance", "map",
    "models", "notifications", "overview", "religion", "tech", "units",
    "victory", "envoys", "tile_purchase", "contribution", "item_purchase",
    "trader_actions", "great_person_pool", "unit_effects", "religion_plan",
)
_EXTRA = {"_helpers": ("SENTINEL",), "notifications": ("BLOCKING_TOOL_MAP", "NOTIFICATION_TOOL_MAP")}


def _export() -> list[str]:
    ns = globals()
    names: list[str] = []
    for mod_name in ("_helpers", *_SUBMODULES):
        mod = _import(f"{__name__}.{mod_name}")
        if mod_name in _SUBMODULES:
            for k, v in vars(mod).items():
                if not k.startswith("_") and getattr(v, "__module__", None) == mod.__name__:
                    ns[k] = v
                    names.append(k)
        for k in _EXTRA.get(mod_name, ()):
            ns[k] = getattr(mod, k)
            names.append(k)
    return names


__all__ = _export()
del _import, _export, _SUBMODULES, _EXTRA
