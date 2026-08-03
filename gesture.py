"""Touch/tap/swipe gesture state machine.

The ring's touch strip only reports directional strokes well (not fine 2D
positioning -- one axis stays flat while the other moves during any given
swipe), so instead of moving the system cursor, swipes fire discrete
actions:

- "arrows" mode (default): swipe up/down/left/right -> arrow key press
- "scroll" mode (double-tap to enable): swipe up/down -> scroll;
  swipe left/right -> Cmd+Shift+] / Cmd+Shift+[ (previous/next tab,
  works in any standard tabbed macOS app)
- while the app switcher is open (Button II): swipe left/right steps via
  Shift+Tab / Tab instead of the current mode's action
- single tap -> Enter; double tap -> toggle arrows/scroll mode;
  triple tap -> Escape (and undoes the double-tap's mode switch)

A stationary hold produces no HID reports at all (the sensor is
movement/delta-triggered, not a position poller), so hold-to-toggle isn't
possible -- hence the tap-count scheme above instead.
"""
import time

from app_switcher import AppSwitcher
from logging_utils import log
from mac_system import warp_mouse_to_frontmost_window
from profiles import ActionRegistry
from system_events import notify, scroll_by

ARROW_FIRE_THRESHOLD = 150     # raw-unit displacement from touch-down to fire an arrow/step
DOUBLE_TAP_WINDOW = 0.35       # max gap between tap release and next touch-down
TAP_MAX_DURATION = 0.25        # max contact duration still counted as a "tap"
TAP_MAX_DRIFT = 60             # max raw-unit movement still counted as a "tap"


class GestureState:
    def __init__(self, action_registry: ActionRegistry, app_switcher: AppSwitcher):
        self.action_registry = action_registry
        self.app_switcher = app_switcher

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

        if self.app_switcher.is_open:
            total_dx = x - self.start_x
            total_dy = y - self.start_y
            if abs(total_dx) >= abs(total_dy):
                self._dispatch_discrete(x, y, horizontal_only=True)
                self.last_x, self.last_y = x, y
                return
            # Vertical movement means the user has moved on from switcher
            # navigation -- auto-close so a forgotten confirm/2nd Button II
            # doesn't leave us stuck ignoring all vertical swipes forever.
            self.app_switcher.close()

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
            action = self.action_registry.resolve("tab_next" if total_dx > 0 else "tab_prev")
            threshold_dist = total_dx
        else:
            override = self.action_registry.scroll_override(
                "scroll_up" if total_dy < 0 else "scroll_down"
            )
            if override is None:
                if not self.warped_this_touch:
                    self.warped_this_touch = True
                    warp_mouse_to_frontmost_window()
                    # The target app needs a moment to actually process the
                    # synthetic mouseMoved event and update its hover state
                    # before a scroll event posted immediately after it will
                    # route correctly.
                    time.sleep(0.05)
                scroll_by(y - self.last_y, self.action_registry.scroll_multiplier())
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
        if self.app_switcher.is_open:
            self.app_switcher.step(forward=(total_dx > 0))
        elif horizontal:
            self.action_registry.do("arrow_right" if total_dx > 0 else "arrow_left")
        else:
            self.action_registry.do("arrow_down" if total_dy > 0 else "arrow_up")

    def on_touch_up(self):
        if self.touching:
            duration = time.monotonic() - self.touch_start_t
            was_tap = duration <= TAP_MAX_DURATION and self.max_drift <= TAP_MAX_DRIFT

            if self.app_switcher.is_open:
                if was_tap:
                    log("Tap -> confirm switcher selection")
                    self.app_switcher.close()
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
                    self.action_registry.do("triple_tap_escape")
            else:
                self.recent_tap_times = []
                self.last_tap_release_t = -999.0
        self.touching = False

    def check_pending_tap(self):
        # Deferred so a tap that turns out to be the first half of a
        # double-tap doesn't also send Enter.
        if not self.pending_tap_enter or self.touching:
            return
        if self.app_switcher.is_open:
            self.pending_tap_enter = False
            return
        if time.monotonic() - self.last_tap_release_t > DOUBLE_TAP_WINDOW:
            self.pending_tap_enter = False
            log("Tap -> Enter")
            self.action_registry.do("tap_enter")
