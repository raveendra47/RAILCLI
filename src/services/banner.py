import os
from rich.align import Align
from rich.panel import Panel
from rich.text import Text
from rich.rule import Rule

from src.services.ui import _rich_console

GRADIENT = [
    "bold #4B8FE8",
    "bold #3EA8E8",
    "bold #2EC0E4",
    "bold #1DDDCD",
    "bold #18E8C0",
    "bold #00F5AA",
]


def clear_screen():
    os.system("cls" if os.name == "nt" else "clear")


def _gradient_text(word: str) -> Text:
    text = Text(justify="center")
    last = len(GRADIENT) - 1
    span = max(len(word) - 1, 1)
    for i, ch in enumerate(word):
        text.append(ch, style=GRADIENT[round(i * last / span)])
    return text


def show_banner():
    clear_screen()
    word = "RAILCLI"
    subtitle = "INDIAN RAILWAYS INTELLIGENCE"

    title = Text(justify="center")
    title.append(_gradient_text(word))
    panel = Panel(
        title,
        border_style="bright_blue",
        padding=(0, 4),
        subtitle=subtitle,
        subtitle_align="center",
    )
    _rich_console.print(panel)
    _rich_console.print(
        Align.center(Text("LIVE  •  FAST  •  LOCAL-FIRST", style="dim cyan"))
    )
    _rich_console.print(Rule(style="bright_blue"))
    _rich_console.print()
