import importlib

_LAZY = {
    "interactive_fare": ("src.interactive.fare", "interactive_fare"),
    "interactive_refund": ("src.interactive.refund", "interactive_refund"),
    "interactive_status": ("src.interactive.status", "interactive_status"),
    "interactive_station": ("src.interactive.station", "interactive_station"),
    "interactive_trains": ("src.interactive.trains", "interactive_trains"),
    "interactive_pnr": ("src.interactive.pnr", "interactive_pnr"),
    "interactive_coach": ("src.interactive.coach", "interactive_coach"),
}

__all__ = [
    "interactive_fare", "interactive_refund",
    "interactive_status", "interactive_station", "interactive_trains",
    "interactive_pnr",
    "interactive_coach",
]


def __getattr__(name):
    if name in _LAZY:
        mod_name, attr = _LAZY[name]
        value = getattr(importlib.import_module(mod_name), attr)
        globals()[name] = value
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    return sorted(set(globals()) | set(_LAZY))
