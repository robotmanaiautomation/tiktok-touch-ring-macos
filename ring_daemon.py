#!/usr/bin/env python3
"""
TikTok Touch Ring J09 -> macOS cursor/gesture daemon.

Entry point only -- see daemon.py for the main loop, hid_protocol.py for the
BLE HID wire format, gesture.py/buttons.py for input interpretation, and
profiles.py for per-app action overrides.
"""
import argparse
import os
import subprocess
import sys


def _ensure_hidapi_loadable():
    """The `hid` package (hidapi bindings) needs libhidapi's dylib
    discoverable via DYLD_LIBRARY_PATH to load via ctypes. Auto-detect it
    through Homebrew so this works on any machine without manual setup or a
    hardcoded venv path -- re-execs this same script once with the
    corrected environment if needed (DYLD_LIBRARY_PATH has to be set before
    the process starts for dyld to honor it, so patching os.environ alone
    isn't enough)."""
    try:
        import hid  # noqa: F401 -- if this succeeds, nothing to do
        return
    except Exception:
        pass

    try:
        result = subprocess.run(
            ["brew", "--prefix", "hidapi"], capture_output=True, text=True, timeout=5
        )
        prefix = result.stdout.strip() if result.returncode == 0 else None
    except Exception:
        prefix = None

    lib_dir = os.path.join(prefix, "lib") if prefix else None
    if not lib_dir or not os.path.isdir(lib_dir):
        print(
            "Could not load libhidapi and couldn't auto-detect it via "
            "`brew --prefix hidapi`.\n"
            "Install it with: brew install hidapi\n"
            "(Or set DYLD_LIBRARY_PATH yourself to the directory containing "
            "libhidapi.dylib.)",
            file=sys.stderr,
        )
        sys.exit(1)

    env = os.environ.copy()
    env["DYLD_LIBRARY_PATH"] = lib_dir
    os.execve(sys.executable, [sys.executable] + sys.argv, env)


def main():
    parser = argparse.ArgumentParser(description="Use the J09 ring on macOS.")
    parser.add_argument(
        "--cursor", action="store_true",
        help="map touch movement to the macOS pointer",
    )
    args = parser.parse_args()
    _ensure_hidapi_loadable()
    from daemon import run

    run(cursor=args.cursor)

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped.")
        sys.exit(0)
