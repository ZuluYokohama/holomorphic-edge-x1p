"""AT-SPI and real keyboard check; run with the private-display helper and dbus-run-session."""
import ctypes
import os
from pathlib import Path
import re
import subprocess
import time
import unittest

import gi
gi.require_version("Atspi", "2.0")
from gi.repository import Atspi, GLib


def descendants(node):
    yield node
    for index in range(node.get_child_count()):
        child = node.get_child_at_index(index)
        if child:
            yield from descendants(child)


def until(check):
    deadline = time.monotonic() + 4
    while time.monotonic() < deadline:
        context = GLib.MainContext.default()
        while context.pending():
            context.iteration(False)
        value = check()
        if value:
            return value
        time.sleep(0.03)
    raise AssertionError("Timed out awaiting an accessibility or keyboard event")


class Keyboard:
    def __init__(self, window):
        self.x = ctypes.CDLL("libX11.so.6")
        self.xt = ctypes.CDLL("libXtst.so.6")
        self.x.XOpenDisplay.argtypes = [ctypes.c_char_p]
        self.x.XOpenDisplay.restype = ctypes.c_void_p
        self.display = self.x.XOpenDisplay(None)
        self.x.XSetInputFocus.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
        self.x.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        self.x.XFlush.argtypes = [ctypes.c_void_p]
        self.x.XCloseDisplay.argtypes = [ctypes.c_void_p]
        self.xt.XTestFakeKeyEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong]
        self.x.XSetInputFocus(self.display, window, 2, 0)
        self.x.XFlush(self.display)

    def press(self, keysym):
        code = self.x.XKeysymToKeycode(self.display, keysym)
        self.xt.XTestFakeKeyEvent(self.display, code, 1, 0)
        self.xt.XTestFakeKeyEvent(self.display, code, 0, 0)
        self.x.XFlush(self.display)


class AccessibleWindow(unittest.TestCase):
    def test_roles_labels_focus_and_channel_toggle(self):
        self.assertEqual(os.environ.get("WIFI_PLANNER_PRIVATE_DISPLAY"), "1", "Use test-on-private-display.sh")
        app = subprocess.Popen(["/usr/bin/python3", "-B", str(Path(__file__).with_name("wifi_planner.py"))],
                               env={**os.environ, "GTK_A11Y": "atspi"})
        self.addCleanup(app.wait, 3)
        self.addCleanup(app.terminate)
        desktop = Atspi.get_desktop(0)
        def our_app():
            for i in range(desktop.get_child_count()):
                child = desktop.get_child_at_index(i)
                if child and child.get_process_id() == app.pid:
                    return child
        root = until(our_app)
        def control(name, role):
            return next((n for n in descendants(root) if n.get_role_name() == role and n.get_name() == name), None)
        home = until(lambda: control("Home access point", "combo box"))
        self.assertIn("exclude its signal", home.get_description())
        self.assertTrue(control("Save plan (.txt)…", "button"))
        self.assertTrue(control("Export data (.json)…", "button"))
        self.assertTrue(control("Before and after…", "button"))
        self.assertEqual(len([n for n in descendants(root) if n.get_role_name() == "check box"]), 13)
        tree = subprocess.check_output(["xwininfo", "-root", "-tree"], text=True)
        window = int(re.search(r'(0x[0-9a-f]+) "Home Wi-Fi Planner"', tree).group(1), 16)
        keyboard = Keyboard(window)
        self.addCleanup(keyboard.x.XCloseDisplay, keyboard.display)
        def focus_name():
            return next((n.get_name() for n in descendants(root) if n.get_state_set().contains(Atspi.StateType.FOCUSED)), "")
        tick = control("Router supports channel 1", "check box")
        self.assertTrue(tick.get_state_set().contains(Atspi.StateType.CHECKED))
        visited_comparison = False
        for _ in range(18):
            before = focus_name()
            if before == tick.get_name():
                break
            if before == "Before and after…" and not visited_comparison:
                keyboard.press(0xff0d)  # Return
                keep = until(lambda: control("Keep before survey", "button"))
                self.assertFalse(keep.get_state_set().contains(Atspi.StateType.SENSITIVE))
                keyboard.press(0xff1b)  # Escape
                until(lambda: control("Keep before survey", "button") is None)
                # This private X server runs without a window manager to refocus the parent.
                keyboard.x.XSetInputFocus(keyboard.display, window, 2, 0)
                keyboard.x.XFlush(keyboard.display)
                until(lambda: focus_name() == before)
                visited_comparison = True
            keyboard.press(0xff09)  # Tab
            until(lambda: focus_name() != before)
        self.assertTrue(visited_comparison)
        self.assertEqual(focus_name(), tick.get_name())
        keyboard.press(0x20)  # Space
        until(lambda: not tick.get_state_set().contains(Atspi.StateType.CHECKED))
        reached = []
        for _ in range(24):
            before = focus_name()
            keyboard.press(0xff09)
            until(lambda: focus_name() != before)
            focused = focus_name()
            if focused in ("Save plan (.txt)…", "Export data (.json)…"):
                reached.append(focused)
            if len(reached) == 2:
                break
        self.assertEqual(reached, ["Save plan (.txt)…", "Export data (.json)…"])



if __name__ == "__main__":
    unittest.main()
