#!/usr/bin/env python3
"""
TikTok Touch Ring J09 -> macOS cursor/gesture daemon.

Reads raw BLE HID reports from the ring via IOHIDManager (through the `hid`
package) and synthesizes system input via CGEvent (Quartz).

Protocol, reverse engineered from live capture (see capture notes):

Digitizer report (report ID 0x05, 11 bytes):
    [0]=0x05  [1]=state (3=touching, 0=released)  [2]=0x00 (pad)
    [3:5]=X uint16 LE   [5:7]=Y uint16 LE   [7:9] and [9:11]=constant (unused)
  Swiping up/down/left/right moves X/Y in the matching screen-coordinate
  direction (X increases rightward, Y increases downward) -- no sign flip
  needed when mapping deltas to CGEvent coordinates.

Consumer report (report ID 0x02, 4 bytes):
    [0]=0x02  [1]=0x00  [2]=0x00  [3]=bitmask (1=Button O, 8=Button II)
  Bitmask is 0 on release.

Button I produces NO HID report on this device (confirmed silent on both
channels), so it can't be used as a physical trigger. A stationary hold also
produces no reports at all (the sensor is movement/delta-triggered, not a
position poller), so we use a double-tap (two quick taps) as the mode toggle
instead.

The ring's touch strip only reports directional strokes well (not fine 2D
positioning -- one axis stays flat while the other moves during any given
swipe), so instead of moving the system cursor, swipes fire discrete actions:

- "arrows" mode (default): swipe up/down/left/right -> arrow key press
- "scroll" mode (double-tap to enable): swipe up/down -> scroll;
  swipe left/right -> Cmd+Shift+] / Cmd+Shift+[ (previous/next tab,
  works in any standard tabbed macOS app)
- while the app switcher is open (Button II): swipe left/right steps via
  Shift+Tab / Tab instead of the current mode's action
- single tap -> Enter; double tap -> toggle arrows/scroll mode;
  triple tap -> Escape (and undoes the double-tap's mode switch)
- Button O -> Dictation; Button II -> app switcher
  (a two-button chord, a same-button double-press, and a long-swipe escalation
  were all tried for a third action, e.g. Mission Control, but none of them
  is detectable/reliable -- the ring's button debounce swallows or merges
  presses that come close together, and the touch strip is too short for a
  single continuous swipe to reach a distinctly "long" displacement)

Requires: DYLD_LIBRARY_PATH pointing at libhidapi (see venv/bin/activate).
"""
import os
import subprocess
import sys
import time

import hid
import Quartz
from AppKit import NSRunningApplication

DEBUG = os.environ.get("RING_DEBUG") == "1"

VENDOR_ID = 0x248A
PRODUCT_ID = 0x8251

# --- Tunables -----------------------------------------------------------
SCROLL_SENSITIVITY = 0.08      # scroll lines per raw digitizer unit
ARROW_FIRE_THRESHOLD = 150     # raw-unit displacement from touch-down to fire an arrow/step
DOUBLE_TAP_WINDOW = 0.35       # max gap between tap release and next touch-down
TAP_MAX_DURATION = 0.25        # max contact duration still counted as a "tap"
TAP_MAX_DRIFT = 60             # max raw-unit movement still counted as a "tap"
RECONNECT_POLL_SEC = 2.0

# Set your Dictation shortcut (System Settings -> Keyboard -> Dictation) to
# match this exact combo: Control+Option+Command+D.
DICTATION_KEYCODE = 0x02   # kVK_ANSI_D
DICTATION_MODIFIERS = (
    Quartz.kCGEventFlagMaskControl
    | Quartz.kCGEventFlagMaskAlternate
    | Quartz.kCGEventFlagMaskCommand
)

TAB_KEYCODE = 0x30           # kVK_Tab
COMMAND_KEYCODE = 0x37       # kVK_Command
RETURN_KEYCODE = 0x24        # kVK_Return
ESCAPE_KEYCODE = 0x35        # kVK_Escape
LEFT_ARROW = 0x7B
RIGHT_ARROW = 0x7C
DOWN_ARROW = 0x7D
UP_ARROW = 0x7E
LEFT_BRACKET = 0x21          # kVK_ANSI_LeftBracket
RIGHT_BRACKET = 0x1E         # kVK_ANSI_RightBracket
D_KEYCODE = 0x02             # kVK_ANSI_D
K_KEYCODE = 0x28             # kVK_ANSI_K


def log(msg: str):
    ts = time.strftime("%H:%M:%S")
    print(f"[{ts}] {msg}", flush=True)


def notify(message: str, title: str = "Ring"):
    try:
        subprocess.run(
            ["osascript", "-e", f'display notification "{message}" with title "{title}"'],
            check=False,
            capture_output=True,
        )
    except Exception:
        pass


# --- CGEvent synthesis ----------------------------------------------------

def scroll_by(dy: float):
    # Positive deltaY in CGEventCreateScrollWheelEvent scrolls content up,
    # which corresponds to the cursor visually moving down -- flip to match
    # natural "swipe down = scroll down" feel.
    multiplier = SCROLL_SENSITIVITY_OVERRIDES.get(frontmost_bundle_id(), 1.0)
    lines = int(-dy * SCROLL_SENSITIVITY * multiplier)
    if DEBUG:
        log(f"scroll_by: dy={dy} multiplier={multiplier} -> lines={lines}")
    event = Quartz.CGEventCreateScrollWheelEvent(
        None, Quartz.kCGScrollEventUnitLine, 1, lines
    )
    Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)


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


def switch_tab(forward: bool):
    keycode = RIGHT_BRACKET if forward else LEFT_BRACKET
    send_key(keycode, Quartz.kCGEventFlagMaskCommand | Quartz.kCGEventFlagMaskShift)
    log(f"Tab switch {'next' if forward else 'previous'}")


def switch_tab_and_wake_cursor_editor(forward: bool):
    # In Cursor, scroll-wheel events silently stop routing to the editor
    # after a tab switch until *some* real keyboard event reaches it -- even
    # though the mouse-move fix already covers app switches. A Down+Up arrow
    # nets to zero cursor movement and edits no text, so it's a safe poke.
    switch_tab(forward)
    send_key(DOWN_ARROW)
    send_key(UP_ARROW)


def trigger_dictation():
    log("Button O -> toggling Dictation")
    send_key(DICTATION_KEYCODE, DICTATION_MODIFIERS)


# App switcher needs a real, standalone Command key-down held across multiple
# Tab taps -- setting the Command flag on each Tab event alone isn't enough
# to keep the switcher UI open between taps.
switcher_open = False


def open_switcher():
    global switcher_open
    cmd_down = Quartz.CGEventCreateKeyboardEvent(None, COMMAND_KEYCODE, True)
    Quartz.CGEventSetFlags(cmd_down, Quartz.kCGEventFlagMaskCommand)
    Quartz.CGEventPost(Quartz.kCGHIDEventTap, cmd_down)
    send_key(TAB_KEYCODE, Quartz.kCGEventFlagMaskCommand)
    switcher_open = True
    log("App switcher opened")


def step_switcher(forward: bool):
    modifiers = Quartz.kCGEventFlagMaskCommand
    if not forward:
        modifiers |= Quartz.kCGEventFlagMaskShift
    send_key(TAB_KEYCODE, modifiers)
    log(f"App switcher step {'forward' if forward else 'back'}")


def close_switcher():
    global switcher_open
    cmd_up = Quartz.CGEventCreateKeyboardEvent(None, COMMAND_KEYCODE, False)
    Quartz.CGEventPost(Quartz.kCGHIDEventTap, cmd_up)
    switcher_open = False
    log("App switcher closed")


def trigger_app_switch():
    log("Button II")
    if switcher_open:
        close_switcher()
    else:
        open_switcher()


# --- Per-app action overrides -------------------------------------------------
#
# Every discrete gesture action is dispatched through do_action(name) instead
# of being called directly, so behavior can be swapped per frontmost app. Add
# entries to APP_PROFILES keyed by bundle identifier to override any action
# for that app; anything not overridden falls back to DEFAULT_ACTIONS.

def _frontmost_window_info():
    # NSWorkspace.sharedWorkspace().frontmostApplication() depends on Cocoa
    # notification delivery, which requires the calling process to be
    # pumping a run loop (NSApplication/CFRunLoop). This daemon never does
    # that, so that property is frozen at whatever was frontmost around
    # startup and never updates again. CGWindowListCopyWindowInfo instead
    # asks the WindowServer directly, which is always live -- windows come
    # back already ordered front-to-back, so the first real (layer 0) one is
    # the actual current frontmost window.
    try:
        windows = Quartz.CGWindowListCopyWindowInfo(
            Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements,
            Quartz.kCGNullWindowID,
        )
    except Exception:
        return None
    for w in windows:
        if w.get("kCGWindowLayer") == 0:
            return w
    return None


def frontmost_bundle_id():
    w = _frontmost_window_info()
    if w is None:
        return None
    pid = w.get("kCGWindowOwnerPID")
    if pid is None:
        return None
    app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
    return app.bundleIdentifier() if app else None


def _move_mouse_to(point):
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


def warp_mouse_to_frontmost_window():
    # CGEventCreateScrollWheelEvent is routed by mouse cursor position (hit
    # testing), not keyboard focus. After switching apps or tabs, the
    # physical mouse is usually still wherever it was left -- often not over
    # the newly frontmost content at all -- so scroll events silently go
    # nowhere useful until the user manually clicks into it. Move the cursor
    # into the actual current frontmost window instead.
    w = _frontmost_window_info()
    bounds = w.get("kCGWindowBounds") if w else None

    if bounds is not None:
        center = (
            bounds["X"] + bounds["Width"] / 2,
            bounds["Y"] + bounds["Height"] / 2,
        )
        log(f"warp_mouse: owner={w.get('kCGWindowOwnerName')!r} -> window center {center}")
        _move_mouse_to(center)
        return

    # No on-screen window found at all -- fall back to the main screen's
    # center, which is still very likely to land inside the frontmost app.
    display_id = Quartz.CGMainDisplayID()
    screen_bounds = Quartz.CGDisplayBounds(display_id)
    center = (
        screen_bounds.origin.x + screen_bounds.size.width / 2,
        screen_bounds.origin.y + screen_bounds.size.height / 2,
    )
    log(f"warp_mouse: no frontmost window found, falling back to screen center {center}")
    _move_mouse_to(center)


def _active_tab_url():
    bundle_id = frontmost_bundle_id()
    if bundle_id == "com.google.Chrome":
        script = 'tell application "Google Chrome" to get URL of active tab of front window'
    elif bundle_id == "com.apple.Safari":
        script = 'tell application "Safari" to get URL of front document'
    else:
        return None
    try:
        result = subprocess.run(
            ["osascript", "-e", script], capture_output=True, text=True, timeout=1.0
        )
        if result.returncode != 0:
            log(f"_active_tab_url osascript error: {result.stderr.strip()}")
            return None
        return result.stdout.strip() or None
    except Exception as e:
        log(f"_active_tab_url exception: {e!r}")
        return None


def toggle_meet_mic_or_dictation():
    url = _active_tab_url()
    log(f"toggle_meet_mic_or_dictation: bundle={frontmost_bundle_id()!r} url={url!r}")
    if url and "meet.google.com" in url:
        log("Button O -> Google Meet mic toggle (Cmd+D)")
        send_key(D_KEYCODE, Quartz.kCGEventFlagMaskCommand)
    else:
        trigger_dictation()


DEFAULT_ACTIONS = {
    "arrow_up": lambda: send_key(UP_ARROW),
    "arrow_down": lambda: send_key(DOWN_ARROW),
    "arrow_left": lambda: send_key(LEFT_ARROW),
    "arrow_right": lambda: send_key(RIGHT_ARROW),
    "tab_next": lambda: switch_tab(forward=True),
    "tab_prev": lambda: switch_tab(forward=False),
    "tap_enter": lambda: send_key(RETURN_KEYCODE),
    "triple_tap_escape": lambda: send_key(ESCAPE_KEYCODE),
    "button_o": trigger_dictation,
    "button_ii_single": trigger_app_switch,
}

# scroll_up/scroll_down have no default entry -- normally vertical swipes in
# scroll mode are a continuous scroll, not a discrete action. An app profile
# can add "scroll_up"/"scroll_down" to replace that with a one-shot action
# instead (see _dispatch_scroll).
APP_PROFILES = {
    "com.google.Chrome": {"button_o": toggle_meet_mic_or_dictation},
    "com.apple.Safari": {"button_o": toggle_meet_mic_or_dictation},
    # Slack's bundle id varies by install (Electron vs Mac App Store build);
    # both are listed so this works regardless of which one you have.
    "com.tinyspeck.slackmacgap": {
        "scroll_up": lambda: send_key(K_KEYCODE, Quartz.kCGEventFlagMaskCommand),
    },
    "com.slack.Slack": {
        "scroll_up": lambda: send_key(K_KEYCODE, Quartz.kCGEventFlagMaskCommand),
    },
    "com.todesktop.230313mzl4w4u92": {  # Cursor
        "tab_next": lambda: switch_tab_and_wake_cursor_editor(True),
        "tab_prev": lambda: switch_tab_and_wake_cursor_editor(False),
    },
}

# Per-app multiplier on SCROLL_SENSITIVITY (1.0 = default speed).
SCROLL_SENSITIVITY_OVERRIDES = {
    "com.todesktop.230313mzl4w4u92": 0.5 / 3,  # Cursor -- half speed, then 3x slower again
}


def resolve_action(name: str):
    profile = APP_PROFILES.get(frontmost_bundle_id(), {})
    return profile.get(name, DEFAULT_ACTIONS[name])


def do_action(name: str):
    resolve_action(name)()


def scroll_override(name: str):
    """Like resolve_action, but for scroll_up/scroll_down which have no
    default entry -- returns None (meaning "use continuous scroll") if unset."""
    profile = APP_PROFILES.get(frontmost_bundle_id(), {})
    return profile.get(name)


# --- Button state -------------------------------------------------------
#
# Neither a two-button chord (O+II at once) nor a same-button double-press
# (II twice quickly) is detectable: the ring's button debounce is long enough
# that pressing "fast" either merges into one report or drops the second
# press entirely. So each button just fires its single action, instantly.

class ButtonState:
    def on_o_press(self):
        do_action("button_o")

    def on_ii_press(self):
        do_action("button_ii_single")


# --- Gesture state machine ------------------------------------------------

class GestureState:
    def __init__(self):
        self.touching = False
        self.mode = "arrows"  # or "scroll"
        self.start_x = 0
        self.start_y = 0
        self.last_x = 0
        self.last_y = 0
        self.touch_start_t = 0.0
        self.max_drift = 0
        self.discrete_fired = False
        self.warped_this_touch = False
        # Tap-run resolution: a swipe's own movement is processed live (it's
        # obviously not a tap), but whether a *tap* was the 1st/2nd/3rd in a
        # rapid sequence can only be known at release, so all tap actions
        # (Enter / mode-toggle / Escape) resolve in on_touch_up, not here.
        self.recent_tap_times = []
        self.last_tap_release_t = -999.0
        self.pending_tap_enter = False

    def on_touch_down(self, x, y):
        self.touching = True
        self.start_x = self.last_x = x
        self.start_y = self.last_y = y
        self.touch_start_t = time.monotonic()
        self.max_drift = 0
        self.discrete_fired = False
        self.warped_this_touch = False

    def on_touch_move(self, x, y):
        if not self.touching:
            self.on_touch_down(x, y)
            return

        drift = max(abs(x - self.start_x), abs(y - self.start_y))
        self.max_drift = max(self.max_drift, drift)

        if switcher_open:
            total_dx = x - self.start_x
            total_dy = y - self.start_y
            if abs(total_dx) >= abs(total_dy):
                self._dispatch_discrete(x, y, horizontal_only=True)
                self.last_x, self.last_y = x, y
                return
            # Vertical movement means the user has moved on from switcher
            # navigation -- auto-close so a forgotten confirm/2nd Button II
            # doesn't leave us stuck ignoring all vertical swipes forever.
            close_switcher()


        if self.mode == "scroll":
            self._dispatch_scroll(x, y)
        else:
            self._dispatch_discrete(x, y, horizontal_only=False)

        self.last_x, self.last_y = x, y

    def _dispatch_scroll(self, x, y):
        # Vertical is normally a continuous scroll, and horizontal is always
        # a discrete tab-switch -- unless an app profile overrides
        # scroll_up/scroll_down with a one-shot action of its own (e.g.
        # Slack's Cmd+K), in which case vertical also becomes discrete.
        total_dx = x - self.start_x
        total_dy = y - self.start_y

        if abs(total_dx) >= abs(total_dy):
            action = resolve_action("tab_next" if total_dx > 0 else "tab_prev")
            threshold_dist = total_dx
        else:
            override = scroll_override("scroll_up" if total_dy < 0 else "scroll_down")
            if override is None:
                if not self.warped_this_touch:
                    self.warped_this_touch = True
                    warp_mouse_to_frontmost_window()
                    # The target app needs a moment to actually process the
                    # synthetic mouseMoved event and update its hover state
                    # before a scroll event posted immediately after it will
                    # route correctly.
                    time.sleep(0.05)
                scroll_by(y - self.last_y)
                return
            action, threshold_dist = override, total_dy

        if self.discrete_fired or abs(threshold_dist) < ARROW_FIRE_THRESHOLD:
            return

        self.discrete_fired = True

        action()
        # Rebase so that if the same continuous touch keeps moving (e.g.
        # turns vertical right after), it isn't still classified against the
        # original touch-down position.
        self.start_x, self.start_y = x, y

    def _dispatch_discrete(self, x, y, horizontal_only: bool):
        if self.discrete_fired:
            return
        total_dx = x - self.start_x
        total_dy = y - self.start_y
        horizontal = abs(total_dx) >= abs(total_dy)
        if horizontal_only and not horizontal:
            return
        if abs(total_dx if horizontal else total_dy) < ARROW_FIRE_THRESHOLD:
            return

        self.discrete_fired = True
        if switcher_open:
            step_switcher(forward=(total_dx > 0))
        elif horizontal:
            do_action("arrow_right" if total_dx > 0 else "arrow_left")
        else:
            do_action("arrow_down" if total_dy > 0 else "arrow_up")

    def on_touch_up(self):
        if self.touching:
            duration = time.monotonic() - self.touch_start_t
            was_tap = duration <= TAP_MAX_DURATION and self.max_drift <= TAP_MAX_DRIFT

            if switcher_open:
                if was_tap:
                    log("Tap -> confirm switcher selection")
                    close_switcher()
                self.recent_tap_times = []
                self.last_tap_release_t = -999.0
            elif was_tap:
                now = time.monotonic()
                if self.recent_tap_times and (now - self.recent_tap_times[-1]) > DOUBLE_TAP_WINDOW:
                    self.recent_tap_times = []
                self.recent_tap_times.append(now)
                self.last_tap_release_t = now

                n = len(self.recent_tap_times)
                if n == 1:
                    self.pending_tap_enter = True
                elif n == 2:
                    self.pending_tap_enter = False
                    self.mode = "scroll" if self.mode == "arrows" else "arrows"
                    log(f"Double-tap -> mode switched to {self.mode!r}")
                    notify(f"Switched to {self.mode} mode")
                elif n >= 3:
                    self.pending_tap_enter = False
                    self.recent_tap_times = []
                    # Undo the double-tap's mode switch -- three taps means
                    # "Escape", not "toggle mode".
                    self.mode = "scroll" if self.mode == "arrows" else "arrows"
                    log("Triple-tap -> Escape")
                    do_action("triple_tap_escape")
            else:
                self.recent_tap_times = []
                self.last_tap_release_t = -999.0
        self.touching = False

    def check_pending_tap(self):
        # Deferred so a tap that turns out to be the first half of a
        # double-tap doesn't also send Enter.
        if not self.pending_tap_enter or self.touching:
            return
        if switcher_open:
            self.pending_tap_enter = False
            return
        if time.monotonic() - self.last_tap_release_t > DOUBLE_TAP_WINDOW:
            self.pending_tap_enter = False
            log("Tap -> Enter")
            do_action("tap_enter")


# --- HID plumbing ----------------------------------------------------------

def find_path():
    for d in hid.enumerate():
        if d["vendor_id"] == VENDOR_ID and d["product_id"] == PRODUCT_ID:
            return d["path"]
    return None


def run():
    gesture = GestureState()
    buttons = ButtonState()
    consumer_buttons = 0

    while True:
        path = find_path()
        if path is None:
            log("Ring not found; waiting...")
            time.sleep(RECONNECT_POLL_SEC)
            continue

        try:
            device = hid.Device(path=path)
        except Exception as e:
            log(f"Failed to open {path}: {e}; retrying...")
            time.sleep(RECONNECT_POLL_SEC)
            continue

        log(f"Connected to ring at {path}")
        try:
            while True:
                data = device.read(64, timeout=50)
                gesture.check_pending_tap()
                if DEBUG and (gesture.touching or data):
                    log(f"tick touching={gesture.touching} mode={gesture.mode} "
                        f"drift={gesture.max_drift} data={data.hex() if data else None}")
                if not data:
                    continue

                report_id = data[0]
                if report_id == 0x05 and len(data) >= 7:
                    state = data[1]
                    x = int.from_bytes(data[3:5], "little")
                    y = int.from_bytes(data[5:7], "little")
                    if state == 3:
                        gesture.on_touch_move(x, y)
                    else:
                        gesture.on_touch_up()

                elif report_id == 0x02 and len(data) >= 4:
                    new_buttons = data[3]
                    pressed = new_buttons & ~consumer_buttons
                    log(f"Consumer report hex={data.hex()} new_buttons={new_buttons:#04x} "
                        f"pressed_edge={pressed:#04x}")
                    if pressed & 0x01:
                        buttons.on_o_press()
                    if pressed & 0x08:
                        buttons.on_ii_press()
                    consumer_buttons = new_buttons

        except Exception as e:
            log(f"Read loop error: {e}; reconnecting...")
        finally:
            try:
                device.close()
            except Exception:
                pass
        time.sleep(RECONNECT_POLL_SEC)


if __name__ == "__main__":
    try:
        run()
    except KeyboardInterrupt:
        print("\nStopped.")
        sys.exit(0)
