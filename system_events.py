"""Low-level CGEvent synthesis primitives. No knowledge of gestures, apps,
or per-app config lives here -- just "do this input action."""
import subprocess

import Quartz

from logging_utils import DEBUG, log

SCROLL_SENSITIVITY = 0.08  # scroll lines per raw digitizer unit
CURSOR_SENSITIVITY = 0.10  # screen points per raw digitizer unit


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
    target_x = current.x + dx * CURSOR_SENSITIVITY
    target_y = current.y + dy * CURSOR_SENSITIVITY

    # Synthetic events can move the pointer outside the desktop. Use the
    # closest on-screen point, allowing movement across adjoining displays.
    status, displays, _ = Quartz.CGGetActiveDisplayList(32, None, None)
    if status != Quartz.kCGErrorSuccess or not displays:
        return

    candidates = []
    for display in displays:
        bounds = Quartz.CGDisplayBounds(display)
        left, top = bounds.origin.x, bounds.origin.y
        right = left + bounds.size.width - 1
        bottom = top + bounds.size.height - 1
        candidates.append((
            min(max(target_x, left), right),
            min(max(target_y, top), bottom),
        ))
    point = min(candidates, key=lambda p: (p[0] - target_x) ** 2 + (p[1] - target_y) ** 2)
    move_mouse(point)


def notify(message: str, title: str = "Ring"):
    try:
        subprocess.run(
            ["osascript", "-e", f'display notification "{message}" with title "{title}"'],
            check=False,
            capture_output=True,
        )
    except Exception:
        pass
