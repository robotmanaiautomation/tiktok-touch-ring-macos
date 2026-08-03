"""Concrete action bodies used as defaults or per-app overrides in the
action registry (see profiles.py)."""
import Quartz

import keycodes
from logging_utils import log
from mac_system import active_tab_url
from system_events import send_key

# Set your Dictation shortcut (System Settings -> Keyboard -> Dictation) to
# match this exact combo: Control+Option+Command+D.
DICTATION_KEYCODE = keycodes.D
DICTATION_MODIFIERS = (
    Quartz.kCGEventFlagMaskControl
    | Quartz.kCGEventFlagMaskAlternate
    | Quartz.kCGEventFlagMaskCommand
)


def trigger_dictation():
    log("Button O -> toggling Dictation")
    send_key(DICTATION_KEYCODE, DICTATION_MODIFIERS)


def toggle_meet_mic_or_dictation():
    url = active_tab_url()
    log(f"toggle_meet_mic_or_dictation: url={url!r}")
    if url and "meet.google.com" in url:
        log("Button O -> Google Meet mic toggle (Cmd+D)")
        send_key(keycodes.D, Quartz.kCGEventFlagMaskCommand)
    else:
        trigger_dictation()


def switch_tab(forward: bool):
    keycode = keycodes.RIGHT_BRACKET if forward else keycodes.LEFT_BRACKET
    send_key(keycode, Quartz.kCGEventFlagMaskCommand | Quartz.kCGEventFlagMaskShift)
    log(f"Tab switch {'next' if forward else 'previous'}")


def switch_tab_with_focus_wake(forward: bool):
    # Scroll-wheel events silently stop routing correctly after a tab switch
    # in several apps (confirmed in Terminal) until *some* real keyboard
    # event reaches the window -- even though the mouse-move fix already
    # covers plain app switches. A solitary Shift press/release has no
    # visible effect in any app (types nothing, moves no cursor, triggers no
    # shortcut). This is the default tab-switch action; apps that need a
    # different poke (e.g. Cursor, below) get their own profile override
    # instead of stacking both pokes on top of each other.
    switch_tab(forward)
    send_key(keycodes.SHIFT)


def switch_tab_and_wake_cursor_editor(forward: bool):
    # Cursor's editor specifically needed a stronger poke than the generic
    # Shift press during testing -- a Down+Up arrow nets to zero cursor
    # movement and edits no text, so it's still a safe, content-free poke.
    switch_tab(forward)
    send_key(keycodes.DOWN_ARROW)
    send_key(keycodes.UP_ARROW)
