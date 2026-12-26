import json
from functools import lru_cache


@lru_cache(maxsize=None)
def load_json(path):
    """Load and cache a JSON file for the process lifetime.

    Data files are static during a run; services only read them. Callers
    must not mutate the returned object (scrapers that write back use their
    own loaders, not this one).
    """
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)
