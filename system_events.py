"""Low-level CGEvent synthesis primitives. No knowledge of gestures, apps,
or per-app config lives here -- just "do this input action."""
import subprocess

import Quartz

from logging_utils import DEBUG, log

SCROLL_SENSITIVITY = 0.08  # scroll lines per raw digitizer unit
CURSOR_SENSITIVITY = 0.5  # screen points per raw digitizer unit


def send_key(keycode: int, modifiers: int = 0):
    down = Quartz.CGEventCreateKeyboardEvent(None, keycode, True)
    up = Quartz.CGEventCreateKeyboardEvent(None, keycode, False)
    # Always set flags explicitly (even to 0) -- otherwise a synthetic event
    # with unset flags can merge with whatever modifier key you're actually
    # physically holding on the real keyboard at that instant (e.g. Shift),
    # turning a plain arrow-key swipe into a text-selection extend.
    Quartz.CGEventSetFlags(down, modifiers)
    Quartz.CGEventSetFlags(up, modifiers)
    Quartz.CGEventPost(Quartz.kCGHIDEventTap, down)
    Quartz.CGEventPost(Quartz.kCGHIDEventTap, up)


def scroll_by(dy: float, multiplier: float = 1.0):
    # Positive deltaY in CGEventCreateScrollWheelEvent scrolls content up,
    # which corresponds to the cursor visually moving down -- flip to match
    # natural "swipe down = scroll down" feel.
    lines = int(-dy * SCROLL_SENSITIVITY * multiplier)
    if DEBUG:
        log(f"scroll_by: dy={dy} multiplier={multiplier} -> lines={lines}")
    event = Quartz.CGEventCreateScrollWheelEvent(
        None, Quartz.kCGScrollEventUnitLine, 1, lines
    )
    Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)


def move_mouse(point):
    # CGWarpMouseCursorPosition silently teleports the cursor without
    # generating a mouseMoved event, so apps that track hover state purely
    # from real mouse-moved events (rather than re-querying cursor position)
    # never notice it moved -- their scroll-routing stays pointed at wherever
    # the cursor was before. Post an actual synthetic mouseMoved event
    # instead, the same way the rest of this daemon synthesizes input.
    event = Quartz.CGEventCreateMouseEvent(
        None, Quartz.kCGEventMouseMoved, point, Quartz.kCGMouseButtonLeft
    )
    Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)


def move_mouse_by(dx: int, dy: int):
    current = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
    move_mouse((
        current.x + dx * CURSOR_SENSITIVITY,
        current.y + dy * CURSOR_SENSITIVITY,
    ))


def notify(message: str, title: str = "Ring"):
    try:
        subprocess.run(
            ["osascript", "-e", f'display notification "{message}" with title "{title}"'],
            check=False,
            capture_output=True,
        )
    except Exception:
        pass
