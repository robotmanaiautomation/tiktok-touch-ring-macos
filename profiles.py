
"""Per-app action overrides.

Every discrete gesture action is dispatched through an ActionRegistry
instead of being called directly, so behavior can be swapped per frontmost
app. Add entries to APP_PROFILES keyed by bundle identifier to override any
action for that app; anything not overridden falls back to DEFAULT_ACTIONS.

This is the file to edit when adding a new per-app binding.
"""
import Quartz

import actions
import keycodes
from app_switcher import AppSwitcher
from mac_system import frontmost_bundle_id
from system_events import send_key

# scroll_up/scroll_down have no default entry -- normally vertical swipes in
# scroll mode are a continuous scroll, not a discrete action. An app profile
# can add "scroll_up"/"scroll_down" to replace that with a one-shot action
# instead (see gesture.GestureState._dispatch_scroll).
APP_PROFILES = {
    "com.google.Chrome": {"button_o": actions.toggle_meet_mic_or_dictation},
    "com.apple.Safari": {"button_o": actions.toggle_meet_mic_or_dictation},
    # Slack's bundle id varies by install (Electron vs Mac App Store build);
    # both are listed so this works regardless of which one you have.
    "com.tinyspeck.slackmacgap": {
        "scroll_up": lambda: send_key(keycodes.K, Quartz.kCGEventFlagMaskCommand),
    },
    "com.slack.Slack": {
        "scroll_up": lambda: send_key(keycodes.K, Quartz.kCGEventFlagMaskCommand),
    },
    "com.todesktop.230313mzl4w4u92": {  # Cursor
        "tab_next": lambda: actions.switch_tab_and_wake_cursor_editor(True),
        "tab_prev": lambda: actions.switch_tab_and_wake_cursor_editor(False),
    },
}

# Per-app multiplier on system_events.SCROLL_SENSITIVITY (1.0 = default speed).
SCROLL_SENSITIVITY_OVERRIDES = {
    "com.todesktop.230313mzl4w4u92": 0.5 / 3,  # Cursor -- half speed, then 3x slower again
}


class ActionRegistry:
    def __init__(self, app_switcher: AppSwitcher):
        self.default_actions = {
            "arrow_up": lambda: send_key(keycodes.UP_ARROW),
            "arrow_down": lambda: send_key(keycodes.DOWN_ARROW),
            "arrow_left": lambda: send_key(keycodes.LEFT_ARROW),
            "arrow_right": lambda: send_key(keycodes.RIGHT_ARROW),
            "tab_next": lambda: actions.switch_tab_with_focus_wake(forward=True),
            "tab_prev": lambda: actions.switch_tab_with_focus_wake(forward=False),
            "tap_enter": lambda: send_key(keycodes.RETURN),
            "triple_tap_escape": lambda: send_key(keycodes.ESCAPE),
            "button_o": actions.trigger_dictation,
            "button_ii_single": app_switcher.toggle,
        }

    def _profile(self):
        return APP_PROFILES.get(frontmost_bundle_id(), {})

    def resolve(self, name: str):
        return self._profile().get(name, self.default_actions[name])

    def do(self, name: str):
        self.resolve(name)()

    def scroll_override(self, name: str):
        """Like resolve(), but for scroll_up/scroll_down which have no
        default entry -- returns None (meaning "use continuous scroll") if
        unset for the current app."""
        return self._profile().get(name)

    def scroll_multiplier(self) -> float:
        return SCROLL_SENSITIVITY_OVERRIDES.get(frontmost_bundle_id(), 1.0)
