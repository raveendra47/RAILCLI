import os
import sys
import time
from contextlib import contextmanager

from rich.live import Live
from rich.spinner import Spinner
from rich.text import Text

from src.services.ui import _rich_console


def clear_screen():
    os.system("cls" if os.name == "nt" else "clear")


def typewriter(text: str, delay: float = 0.018, style: str = "bold cyan") -> None:
    for ch in text:
        _rich_console.print(ch, end="", style=style, highlight=False)
        time.sleep(delay)
    _rich_console.print()


def pulse_title(title: str, subtitle: str | None = None) -> None:
    colors = ("#4B8FE8", "#27C1DD", "#00F5AA")
    for color in colors:
        _rich_console.print(f"  {title}", style=f"bold {color}", end="\r", highlight=False)
        time.sleep(0.09)
    _rich_console.print(f"  {title}", style="bold #00F5AA", highlight=False)
    if subtitle:
        _rich_console.print(f"  {subtitle}", style="dim cyan", highlight=False)


@contextmanager
def loading(message: str, spinner: str = "dots"):
    """Show an animated spinner around a blocking operation."""
    try:
        indicator = Spinner(spinner, text=Text(message, style="bold cyan"), style="cyan")
    except KeyError:
        indicator = Spinner("dots", text=Text(message, style="bold cyan"), style="cyan")
    with Live(indicator, console=_rich_console, refresh_per_second=12, transient=True):
        yield


def success(text: str) -> None:
    _rich_console.print(f"  ✓ {text}", style="bold green")


def transition(label: str) -> None:
    line = "─" * min(max(len(label) + 4, 24), 72)
    _rich_console.print()
    _rich_console.print(f"  [{label}]", style="bold cyan")
    _rich_console.print(f"  {line}", style="dim blue")
