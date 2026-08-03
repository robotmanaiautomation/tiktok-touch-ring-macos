"""Queries for macOS system state: which app/window is frontmost, what's
in it, and nudging the mouse cursor to help synthetic input route right."""
import subprocess

import Quartz
from AppKit import NSRunningApplication

from logging_utils import log
from system_events import move_mouse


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
        move_mouse(center)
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
    move_mouse(center)


def active_tab_url():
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
            log(f"active_tab_url osascript error: {result.stderr.strip()}")
            return None
        return result.stdout.strip() or None
    except Exception as e:
        log(f"active_tab_url exception: {e!r}")
        return None
