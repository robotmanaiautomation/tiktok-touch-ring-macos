"""Button O / Button II press handling.

Neither a two-button chord (O+II at once) nor a same-button double-press
(II twice quickly) is detectable: the ring's button debounce is long enough
that pressing "fast" either merges into one report or drops the second
press entirely. So each button just fires its single action, instantly.

Button I produces no HID report on this device at all, so it can't be
mapped to anything.
"""
from profiles import ActionRegistry


class ButtonState:
    def __init__(self, action_registry: ActionRegistry):
        self.action_registry = action_registry

    def on_o_press(self):
        self.action_registry.do("button_o")

    def on_ii_press(self):
        self.action_registry.do("button_ii_single")
