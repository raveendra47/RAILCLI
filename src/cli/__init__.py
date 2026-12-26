import importlib

_LAZY = {
    "cli_fare": ("src.cli.fare", "cli_fare"),
    "USAGE_FARE": ("src.cli.fare", "USAGE_FARE"),
    "cli_cancel": ("src.cli.refund", "cli_cancel"),
    "cli_refund": ("src.cli.refund", "cli_refund"),
    "USAGE_REFUND": ("src.cli.refund", "USAGE_REFUND"),
    "cli_status": ("src.cli.status", "cli_status"),
    "cli_station": ("src.cli.station", "cli_station"),
    "cli_trains": ("src.cli.trains", "cli_trains"),
    "cli_peak": ("src.cli.peak", "cli_peak"),
    "cli_pnr": ("src.cli.pnr", "cli_pnr"),
    "cli_coach": ("src.cli.coach", "cli_coach"),
    "USAGE_COACH": ("src.cli.coach", "USAGE_COACH"),
}

__all__ = [
    "cli_fare", "USAGE_FARE",
    "cli_cancel", "cli_refund", "USAGE_REFUND",
    "cli_status", "cli_station", "cli_trains",
    "cli_peak",
    "cli_pnr",
    "cli_coach", "USAGE_COACH",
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
