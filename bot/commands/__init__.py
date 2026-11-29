"""Slash-command registry.

To add a command, create a module in this folder:

    from . import command

    @command("hello", "Say hi")
    async def hello(update, context):
        await update.effective_message.reply_text("hi")

then add the module name to MODULES below. main.py registers everything and
publishes the list to Telegram's command menu.
"""
from __future__ import annotations

import importlib
from dataclasses import dataclass
from typing import Awaitable, Callable

from telegram import Update
from telegram.ext import ContextTypes

Handler = Callable[[Update, ContextTypes.DEFAULT_TYPE], Awaitable[None]]


@dataclass
class Command:
    name: str
    description: str
    handler: Handler
    menu: bool = True  # show in Telegram's "/" menu


REGISTRY: dict[str, Command] = {}

MODULES = ["start", "digest", "companies", "prefs", "edit", "resume", "status"]


def command(name: str, description: str, menu: bool = True):
    def deco(fn: Handler) -> Handler:
        REGISTRY[name] = Command(name, description, fn, menu)
        return fn
    return deco


def load_all() -> dict[str, Command]:
    for m in MODULES:
        importlib.import_module(f"{__name__}.{m}")
    return REGISTRY
