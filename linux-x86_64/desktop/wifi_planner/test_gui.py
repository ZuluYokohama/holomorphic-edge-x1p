"""Run with a private display (e.g. xvfb-run -a /usr/bin/python3 -B test_gui.py)."""
import json
import os
import re
import subprocess
from pathlib import Path
import tempfile
from unittest.mock import patch
from unittest import TestCase, main

from model import Radio, Survey, clock, manual
from wifi_planner import Application, Gio, GLib, Gtk


def children(widget):
    yield widget
    child = widget.get_first_child()
    while child:
        yield from children(child)
        child = child.get_next_sibling()


def settle(milliseconds=450):
    loop = GLib.MainLoop()
    def finish():
        loop.quit()
        return GLib.SOURCE_REMOVE
    GLib.timeout_add(milliseconds, finish)
    loop.run()


class NativePlannerCheck(TestCase):
    def test_other_band_does_not_pick_home_radio(self):
        app = Application()
        app.set_application_id("org.missionlab.HomeWifiPlanner.BandTest")
        app.set_flags(Gio.ApplicationFlags.NON_UNIQUE)
        app.register(None)
        app.activate()
        win = app.get_active_window()
        self.addCleanup(app.quit)
        self.addCleanup(win.close)
        win.set_default_size(390,640)
        with patch("wifi_planner.clock", return_value=100):
            radios = (Radio("a","Same network name",6,85,98),Radio("b","Same network name",1,60,99))
            win.set_survey(Survey("NetworkManager",radios,0,2,("5 GHz",)))
            settle()
            self.assertIsNone(win.own_key())
            self.assertIn("This computer is connected on 5 GHz",win.source_label.get_text())
            self.assertIn("choose your router’s 2.4 GHz radio",win.reason.get_text())
            self.assertFalse(win.export_button.get_sensitive())
            _, bounds = win.reason.compute_bounds(win)
            self.assertLessEqual(bounds.get_y()+bounds.get_height(),win.get_height())
            self.assertTrue(win.home_shortcut.get_visible())
            _, action_bounds = win.home_shortcut.compute_bounds(win)
            self.assertLessEqual(action_bounds.get_y()+action_bounds.get_height(),win.get_height())
            adj = win.get_child().get_hadjustment()
            self.assertLessEqual(adj.get_upper(),adj.get_page_size()+1)
            preview = os.environ.get("WIFI_PLANNER_BAND_PREVIEW")
            if preview:
                from PIL import ImageGrab
                geom = subprocess.check_output(["xwininfo","-name","Home Wi-Fi Planner"],text=True)
                x,y,w,h = [int(re.search(key+r":\s+(-?\d+)",geom).group(1)) for key in
                           ("Absolute upper-left X","Absolute upper-left Y","Width","Height")]
                ImageGrab.grab(xdisplay=os.environ["DISPLAY"]).crop((x,y,x+w,y+h)).save(preview)
            win.home_shortcut.emit("clicked")
            settle()
            self.assertTrue(win.get_focus() == win.home or win.get_focus().is_ancestor(win.home))
            _, home_bounds = win.home.compute_bounds(win)
            self.assertLessEqual(home_bounds.get_y()+home_bounds.get_height(),win.get_height())
            self.assertIsNone(win.own_key())
            # Same scoring data, different active connection.
            win.set_survey(Survey("NetworkManager",radios,0,2,("6 GHz",)))
            self.assertIn("6 GHz",win.source_label.get_text())
            self.assertNotIn("5 GHz",win.source_label.get_text())
            win.set_survey(Survey("NetworkManager",radios,0,2))
            self.assertNotIn("connected on",win.source_label.get_text())
            self.assertFalse(win.home_shortcut.get_visible())
            self.assertNotIn("This planner compares 2.4 GHz radios",win.reason.get_text())
            win.set_survey(Survey("NetworkManager",(),0,2,("other",)))
            self.assertIn("another Wi-Fi band",win.source_label.get_text())
            self.assertIn("enter a 2.4 GHz survey manually",win.reason.get_text())
            win.set_survey(Survey("NetworkManager",radios,0,2,("5 GHz",)))
            win.home.set_selected(2)
            win.allowed[1].set_active(True)
            self.assertTrue(win.export_button.get_sensitive())
            self.assertEqual(win.report["counts"]["neighbors"],1)
            self.assertNotIn("5 GHz",json.dumps(win.report))

    def test_cached_neighbor_retry_in_place(self):
        app = Application()
        app.set_application_id("org.missionlab.HomeWifiPlanner.RetryTest")
        app.set_flags(Gio.ApplicationFlags.NON_UNIQUE)
        app.register(None)
        app.activate()
        win = app.get_active_window()
        self.addCleanup(app.quit)
        self.addCleanup(win.close)
        win.set_default_size(390, 640)
        settle()

        def snapshot(home_seen, neighbor_seen):
            return Survey("NetworkManager", (Radio("home","Test router",6,95,home_seen),
                                             Radio("neighbor","Test neighbor",6,60,neighbor_seen)))

        def action(text, kind=Gtk.Button):
            return next(w for w in children(win.history_window)
                        if isinstance(w, kind) and w.get_label() == text)

        def reread():
            generation = win.generation
            action("Read local cache again").emit("clicked")
            for _ in range(30):
                settle(40)
                if win.generation > generation:
                    return
            self.fail("Timed out waiting for the local cache reader")

        with patch("wifi_planner.clock", return_value=100) as timer, patch("wifi_planner.load_survey",
                side_effect=(snapshot(110,95), snapshot(120,119))) as reader:
            win.set_survey(snapshot(98,95))
            win.home.set_selected(2)
            for ch in (1,6,11):
                win.allowed[ch].set_active(True)
            win.history_button.emit("clicked")
            action("Keep before survey").emit("clicked")
            baseline, dialog = win.before, win.history_window
            timer.return_value = 111
            reread()
            self.assertIs(win.before, baseline)
            self.assertIs(win.history_window, dialog)
            self.assertIsNone(win.paired)
            self.assertFalse(action("Compare surveys").get_sensitive())
            messages = [w.get_text() for w in children(dialog) if isinstance(w, Gtk.Label)]
            self.assertTrue(any("All cached neighbor readings" in message for message in messages))
            retry = action("Read local cache again")
            self.assertTrue(retry.get_sensitive())
            self.assertLessEqual(dialog.get_width(), 390)
            _, bounds = retry.compute_bounds(dialog)
            self.assertLessEqual(bounds.get_y() + bounds.get_height(), dialog.get_height())
            preview = os.environ.get("WIFI_PLANNER_RETRY_PREVIEW")
            if preview:
                from PIL import ImageGrab
                geom = subprocess.check_output(["xwininfo", "-name", "Before and after"],text=True)
                x,y,w,h = [int(re.search(key+r":\s+(-?\d+)",geom).group(1)) for key in
                           ("Absolute upper-left X","Absolute upper-left Y","Width","Height")]
                ImageGrab.grab(xdisplay=os.environ["DISPLAY"]).crop((x,y,x+w,y+h)).save(preview)
            timer.return_value = 125
            reread()
            self.assertEqual(reader.call_count, 2)
            self.assertIs(win.history_window, dialog)
            action("Same router and location", Gtk.CheckButton).set_active(True)
            action("Compare surveys").emit("clicked")
            self.assertEqual(win.paired["after"]["oldest_neighbor_age_seconds"], 6)
            self.assertEqual(win.paired["after"]["counts"]["neighbors"], 1)
            self.assertIs(win.before, baseline)
            dialog.response(Gtk.ResponseType.CLOSE)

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

    def test_native_save_formats_cancel_and_error(self):
        self.assertTrue(Gtk.init_check())
        app = Application()
        app.set_application_id("org.missionlab.HomeWifiPlanner.ExportTest")
        app.set_flags(Gio.ApplicationFlags.NON_UNIQUE)
        app.register(None)
        app.activate()
        win = app.get_active_window()
        self.addCleanup(app.quit)
        self.addCleanup(win.close)
        def choose(button, dest, response, before_response=None):
            button.emit("clicked")
            self.assertIsInstance(win.active_dialog, Gtk.FileChooserNative)
            settle(180)
            # The private-display helper selects GTK's in-process native dialog backend.
            dialog = next(w for w in Gtk.Window.get_toplevels() if isinstance(w, Gtk.FileChooserDialog) and w.get_visible())
            self.assertEqual(dialog.get_current_name().startswith("example-"), win.survey.source == "example")
            dialog.set_current_folder(Gio.File.new_for_path(str(dest.parent)))
            settle(180)
            dialog.set_current_name(dest.name)
            settle(120)
            self.assertEqual(dialog.get_file().get_path(), str(dest))
            if before_response:
                before_response()
            dialog.get_widget_for_response(response).emit("clicked")
            for _ in range(20):
                settle(50)
                if win.active_dialog is None:
                    break
            self.assertIsNone(win.active_dialog)

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            chosen = root / "my chosen plan.txt"
            choose(win.plan_button, chosen, Gtk.ResponseType.ACCEPT)
            self.assertIn("Recommended channel   11", chosen.read_text())
            self.assertIn("EXAMPLE WI-FI CHANNEL PLAN", chosen.read_text())
            chosen_data = root / "my chosen scores.json"
            choose(win.export_button, chosen_data, Gtk.ResponseType.ACCEPT)
            self.assertEqual(json.loads(chosen_data.read_text()), win.report)
            canceled = root / "canceled.txt"
            choose(win.plan_button, canceled, Gtk.ResponseType.CANCEL)
            self.assertFalse(canceled.exists())
            failed = root / "unwritten.txt"
            with patch("wifi_planner.export_to", side_effect=OSError("disk full")):
                choose(win.plan_button, failed, Gtk.ResponseType.ACCEPT)
            self.assertFalse(failed.exists())
            self.assertIn("Could not save", win.message.get_text())
            with patch("wifi_planner.clock", return_value=1000) as fake_clock:
                win.set_survey(manual("1, 50", 1000))
                win.home.set_selected(1)
                win.allowed[1].set_active(True)
                stale = root / "expired-while-saving.txt"
                choose(win.plan_button, stale, Gtk.ResponseType.ACCEPT,
                       before_response=lambda: setattr(fake_clock, "return_value", 1301))
                self.assertFalse(stale.exists())
                self.assertIn("survey changed", win.message.get_text())

    def test_before_after_native_flow_and_compact_export(self):
        app = Application()
        app.set_application_id("org.missionlab.HomeWifiPlanner.CompareTest")
        app.set_flags(Gio.ApplicationFlags.NON_UNIQUE)
        app.register(None)
        app.activate()
        win = app.get_active_window()
        self.addCleanup(app.quit)
        self.addCleanup(win.close)
        win.set_default_size(390,640)
        settle()
        def control(text, kind=Gtk.Button):
            return next(w for w in children(win.history_window)
                        if isinstance(w,kind) and w.get_label()==text)
        def enter(text):
            win.manual_dialog()
            dlg=win.active_dialog
            settle()
            self.assertLessEqual(dlg.get_width(),390)
            entry=next(w for w in children(dlg) if isinstance(w,Gtk.TextView))
            entry.get_buffer().set_text(text)
            dlg.response(Gtk.ResponseType.OK)
            win.home.set_selected(2)
        with patch("wifi_planner.clock",return_value=100) as timer:
            enter("6,96\n1,65\n6,91\n11,20")
            for ch in (1,6,11): win.allowed[ch].set_active(True)
            win.history_button.emit("clicked")
            control("Keep before survey").emit("clicked")
            self.assertFalse(control("Compare surveys").get_sensitive())
            win.history_window.response(Gtk.ResponseType.CLOSE)
            timer.return_value=190
            enter("11,96\n1,65\n6,84\n11,35")
            self.assertTrue(win.allowed[11].get_active())
            win.history_button.emit("clicked")
            self.assertFalse(control("Compare surveys").get_sensitive())
            control("Same router and location", Gtk.CheckButton).set_active(True)
            control("Compare surveys").emit("clicked")
            self.assertEqual(win.paired["change_twentieths"],-1120)
            settle()
            self.assertLessEqual(win.history_window.get_width(),390)
            self.assertEqual(win.history_scroll.get_vadjustment().get_value(),0)
            preview=os.environ.get("WIFI_PLANNER_AFTER_PREVIEW")
            if preview:
                from PIL import ImageGrab
                geom=subprocess.check_output(["xwininfo","-name","Before and after"],text=True)
                fields=[int(re.search(key+r":\s+(-?\d+)",geom).group(1)) for key in
                        ("Absolute upper-left X","Absolute upper-left Y","Width","Height")]
                x,y,w,h=fields
                ImageGrab.grab(xdisplay=os.environ["DISPLAY"]).crop((x,y,x+w,y+h)).save(preview)
            with tempfile.TemporaryDirectory() as folder:
                for fmt in ("json","txt"):
                    control(f"Save comparison (.{fmt})…").emit("clicked")
                    settle(150)
                    chooser=next(w for w in Gtk.Window.get_toplevels()
                                 if isinstance(w,Gtk.FileChooserDialog) and w.get_visible())
                    chooser.set_current_folder(Gio.File.new_for_path(folder))
                    settle(200)
                    self.assertEqual(chooser.get_current_name(),"wifi-before-after."+fmt)
                    chooser.get_widget_for_response(Gtk.ResponseType.ACCEPT).emit("clicked")
                    for _ in range(20):
                        settle(50)
                        if win.active_dialog is None: break
                    saved=(Path(folder)/("wifi-before-after."+fmt)).read_text()
                    if fmt=="json":self.assertEqual(json.loads(saved),win.paired)
                    else:self.assertIn("fell by 56 points",saved)
            control("Clear saved comparison").emit("clicked")
            self.assertIsNone(win.before)
            win.history_window.response(Gtk.ResponseType.CLOSE)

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
