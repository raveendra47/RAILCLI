"""Interactive coach-position lookup (sequential prompts, shared display)."""

from prompt_toolkit.shortcuts import prompt as pt_prompt

from src.display.coach import print_coach_result
from src.services.coach_position import CoachPosition
from src.services.tui_kit import consume_pending
from src.services.validators import validate_station, validate_train


def interactive_coach(initial_train: str | None = None) -> dict | None:
    """Prompt for train / station / coach, then show the rake view."""
    pending = consume_pending("coach")
    start_train = str(initial_train or pending.get("train") or "").strip()
    start_station = str(pending.get("station") or "").strip()
    start_coach = str(pending.get("coach") or "").strip().upper()

    while True:
        raw_train = pt_prompt("Train number: ", default=start_train).strip()
        ok, tnum = validate_train(raw_train)
        if ok:
            break
        print(tnum)

    raw_station = pt_prompt("Boarding station code (blank = origin formation): ", default=start_station).strip()
    station = ""
    if raw_station:
        ok, val = validate_station(raw_station)
        if not ok:
            print(val)
        else:
            station = val

    coach = pt_prompt("Your coach code (blank = none, e.g. B2): ", default=start_coach).strip().upper()

    result = CoachPosition().get_coach_position(tnum, station)
    print_coach_result(result, coach)
    return None
