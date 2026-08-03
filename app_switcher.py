"""Owns the Cmd+Tab app-switcher's open/closed state.

The switcher needs a real, standalone Command key-down held across multiple
Tab taps -- setting the Command flag on each Tab event alone isn't enough
to keep the switcher UI open between taps.
"""
import Quartz

import keycodes
from logging_utils import log
from system_events import send_key


class AppSwitcher:
    def __init__(self):
        self.is_open = False

    def open(self):
        cmd_down = Quartz.CGEventCreateKeyboardEvent(None, keycodes.COMMAND, True)
        Quartz.CGEventSetFlags(cmd_down, Quartz.kCGEventFlagMaskCommand)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, cmd_down)
        send_key(keycodes.TAB, Quartz.kCGEventFlagMaskCommand)
        self.is_open = True
        log("App switcher opened")

    def step(self, forward: bool):
        modifiers = Quartz.kCGEventFlagMaskCommand
        if not forward:
            modifiers |= Quartz.kCGEventFlagMaskShift
        send_key(keycodes.TAB, modifiers)
        log(f"App switcher step {'forward' if forward else 'back'}")

    def close(self):
        cmd_up = Quartz.CGEventCreateKeyboardEvent(None, keycodes.COMMAND, False)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, cmd_up)
        self.is_open = False
        log("App switcher closed")

    def toggle(self):
        log("Button II")
        if self.is_open:
            self.close()
        else:
            self.open()
