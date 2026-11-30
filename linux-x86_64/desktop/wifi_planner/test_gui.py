"""Run with a private display (e.g. xvfb-run -a /usr/bin/python3 -B test_gui.py)."""
import os
from unittest import TestCase, main

from model import Radio, Survey, clock
from wifi_planner import Application, Gio, GLib, Gtk


def children(widget):
    yield widget
    child = widget.get_first_child()
    while child:
        yield from children(child)
        child = child.get_next_sibling()


class NativePlannerCheck(TestCase):
    def test_compact_width_and_unknown_neighbor_width(self):
        self.assertTrue(Gtk.init_check(), "A private graphics display is required")
        app = Application()
        app.set_application_id("org.missionlab.HomeWifiPlanner.CompactTest")
        app.set_flags(Gio.ApplicationFlags.NON_UNIQUE)
        app.register(None)
        app.activate()
        win = app.get_active_window()
        try:
            win.set_default_size(390, 640)
            def settle():
                loop = GLib.MainLoop()
                def finish():
                    loop.quit()
                    return GLib.SOURCE_REMOVE
                GLib.timeout_add(450, finish)
                loop.run()
            settle()
            adj = win.get_child().get_hadjustment()
            self.assertLessEqual(win.get_width(), 390)
            self.assertLessEqual(adj.get_upper(), adj.get_page_size() + 1)
            _, bounds = win.headline.compute_bounds(win)
            self.assertLess(bounds.get_y() + bounds.get_height(), win.get_height())
            self.assertIn("Example only", win.action_hint.get_text())
            preview = os.environ.get("WIFI_PLANNER_COMPACT_PREVIEW")
            if preview:
                from PIL import ImageGrab
                image = ImageGrab.grab(xdisplay=os.environ["DISPLAY"])
                image.crop((0, 0, 390, 640)).save(preview)
            data = Survey("NetworkManager", (
                Radio("aa", "A very long home radio network name", 6, 80, clock()),
                Radio("bb", "Neighbor", 1, 40, clock(), width=None)))
            win.set_survey(data)
            win.home.set_selected(2)
            win.allowed[6].set_active(True)
            settle()
            self.assertIn("unreported width", win.action_hint.get_text())
            self.assertLessEqual(adj.get_upper(), adj.get_page_size() + 1)
        finally:
            win.close()
            app.quit()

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
