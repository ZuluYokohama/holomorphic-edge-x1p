"""Run with a private display (e.g. xvfb-run -a /usr/bin/python3 -B test_gui.py)."""
import sys
from unittest import TestCase, main

from wifi_planner import Application, Gio, GLib, Gtk


def children(widget):
    yield widget
    child = widget.get_first_child()
    while child:
        yield from children(child)
        child = child.get_next_sibling()


class NativePlannerCheck(TestCase):
    def test_home_manual_and_controls(self):
        self.assertTrue(Gtk.init_check(), "A private graphics display is required")
        app = Application()
        app.set_flags(Gio.ApplicationFlags.NON_UNIQUE)
        app.register(None)
        app.activate()
        win = app.get_active_window()
        try:
            self.assertEqual(win.headline.get_text(), "Channel 11")
            self.assertTrue(win.export_button.get_sensitive())
            win.allowed[11].set_active(False)
            self.assertEqual(win.report["preferred_channel"], 1)
            win.manual_dialog()
            dialog = win.active_dialog
            entry = next(w for w in children(dialog) if isinstance(w, Gtk.TextView))
            entry.get_buffer().set_text("6, 130")
            dialog.response(Gtk.ResponseType.OK)
            self.assertIs(win.active_dialog, dialog)
            entry.get_buffer().set_text("1, 80\n6, 90")
            dialog.response(Gtk.ResponseType.OK)
            self.assertEqual(win.survey.source, "manual")
            self.assertFalse(win.export_button.get_sensitive())
            win.home.set_selected(2)
            self.assertEqual(win.report["status"], "choose_channels")
            win.allowed[1].set_active(True)
            win.allowed[6].set_active(True)
            self.assertEqual(win.headline.get_text(), "Keep channel 1")
            self.assertEqual(win.report["best_channels"], [1])
            win.home.set_selected(1)
            win.current.set_selected(6)
            self.assertTrue(win.manual_current.get_visible())
            self.assertEqual(win.report["reduction_twentieths"], 200)
            self.assertTrue(win.export_button.get_sensitive())
        finally:
            win.close()
            app.quit()


if __name__ == "__main__":
    main()
