#!/usr/bin/python3
"""Home Wi-Fi Planner — GTK4 application for local, user-directed channel planning."""
from pathlib import Path
import sys
import threading

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gio, GLib, Gtk, Pango

from model import CHANNELS, Survey, clock, compare, example, export_to, manual, points
from network import load_survey
from comparison import comparison_lines, export_comparison, take_before, take_after


def label(text="", style=None):
    widget = Gtk.Label(label=text, xalign=0, wrap=True, selectable=False)
    widget.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
    if style:
        widget.add_css_class(style)
    return widget


def box(space=8, horizontal=False):
    return Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL if horizontal else Gtk.Orientation.VERTICAL, spacing=space)


def inset(widget, margin):
    for side in ("top", "bottom", "start", "end"):
        getattr(widget, "set_margin_" + side)(margin)


def button(caption, callback):
    widget = Gtk.Button(label=caption)
    widget.connect("clicked", callback)
    return widget


def flow(maximum, minimum=1):
    widget = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True,
                         min_children_per_line=minimum, max_children_per_line=maximum,
                         row_spacing=3, column_spacing=5, activate_on_single_click=False)
    widget.set_valign(Gtk.Align.START)
    return widget


def add_to_flow(container, widget):
    container.insert(widget, -1)
    child = widget.get_parent()
    child.set_focusable(False)


def dropdown(items):
    return Gtk.DropDown.new_from_strings(items)


def name_control(widget, title, description=None):
    widget.update_property([Gtk.AccessibleProperty.LABEL], [title])
    if description:
        widget.update_property([Gtk.AccessibleProperty.DESCRIPTION], [description])


def radio_factory():
    factory = Gtk.SignalListItemFactory()
    def setup(_, item):
        text = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.MIDDLE, max_width_chars=27)
        item.set_child(text)
    def bind(_, item):
        name = item.get_item().get_string()
        item.get_child().set_label(name)
        item.get_child().set_tooltip_text(name)
    factory.connect("setup", setup)
    factory.connect("bind", bind)
    return factory


STATUSES = {
    "choose_home": ("Identify your home radio", "Select your own access point, or confirm it is absent. Its signal is excluded from the comparison."),
    "choose_channels": ("Select supported channels", "Check the 20 MHz channels available in your router’s 2.4 GHz settings."),
    "no_observations": ("No 2.4 GHz observations", "Read Wi-Fi again after NetworkManager refreshes, or enter observations manually."),
    "stale_home": ("Refresh the home observation", "The selected home radio has an unknown age or was last observed over five minutes ago."),
    "no_neighbors": ("No fresh neighbors to compare", "The survey has no other usable 2.4 GHz observations. Read a fresh survey before choosing a channel."),
    "unsupported_width": ("Wider or nonstandard radio present", "A neighboring radio reports a width other than 20 MHz. Its occupied spectrum cannot be determined from this survey."),
}


class Planner(Gtk.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="Home Wi-Fi Planner", default_width=970, default_height=765)
        self.updating = False
        self.request = 0
        self.active_dialog = None
        self.survey = example()
        self.report = None
        self.before = None
        self.paired = None
        self.generation = 0
        self.history_window = None
        self.plan_button = button("Save plan (.txt)…", lambda *_: self.save("txt"))
        self.plan_button.set_tooltip_text("Save a readable channel plan")
        self.export_button = button("Export data (.json)…", lambda *_: self.save("json"))
        self.export_button.set_tooltip_text("Save aggregate scores to a local JSON file")
        bar = Gtk.HeaderBar()
        bar.set_title_widget(Gtk.Label(label="Home Wi-Fi Planner"))
        self.set_titlebar(bar)

        scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.EXTERNAL)
        self.set_child(scroll)
        page = box(12)
        inset(page, 20)
        scroll.set_child(page)
        page.append(label("2.4 GHz channel planner", "planner-title"))
        page.append(label("Compare channel overlap using nearby Wi-Fi observations."))
        actions = flow(4)
        actions.set_halign(Gtk.Align.START)
        page.append(actions)
        self.read_button = button("Read local Wi-Fi", self.read_wifi)
        self.read_button.add_css_class("suggested-action")
        self.history_button = button("Before and after…", self.show_history)
        for w in (self.read_button, button("Enter manually…", self.manual_dialog),
                  button("Use example", lambda *_: self.set_survey(example())), self.history_button):
            add_to_flow(actions, w)
        self.source_label = label()
        self.source_label.add_css_class("channel")
        page.append(self.source_label)
        self.message = label()
        self.message.set_visible(False)
        page.append(self.message)

        panels = box(12, horizontal=True)
        panels.set_homogeneous(True)
        page.append(panels)

        settings = box(8)
        settings.set_size_request(280, -1)
        settings.add_css_class("panel")
        panels.append(settings)
        settings.append(label("Router settings", "section-title"))
        home_label = label("_Home access point")
        home_label.set_use_underline(True)
        settings.append(home_label)
        self.home = dropdown(["Choose a radio…"])
        self.home.set_factory(radio_factory())
        self.home.set_list_factory(radio_factory())
        name_control(self.home, "Home access point", "Select your own radio to exclude its signal. Choose Home radio is absent if it is missing.")
        self.home.set_hexpand(True)
        home_label.set_mnemonic_widget(self.home)
        self.home.connect("notify::selected", self.refresh)
        settings.append(self.home)
        self.manual_current = box(4)
        current_label = label("_Current router channel")
        current_label.set_use_underline(True)
        self.manual_current.append(current_label)
        self.current = dropdown(["Unknown"] + [str(ch) for ch in range(1, 15)])
        name_control(self.current, "Current router channel")
        current_label.set_mnemonic_widget(self.current)
        self.current.connect("notify::selected", self.refresh)
        self.manual_current.append(self.current)
        settings.append(self.manual_current)
        settings.append(label("Supported channels", "channel"))
        settings.append(label("Select only channels offered by your router at 20 MHz.", "footnote"))
        channels = flow(5)
        settings.append(channels)
        self.allowed = {}
        for ch in CHANNELS:
            tick = Gtk.CheckButton(label=str(ch))
            name_control(tick, f"Router supports channel {ch}")
            tick.connect("toggled", self.refresh)
            self.allowed[ch] = tick
            add_to_flow(channels, tick)

        results = box(8)
        results.set_size_request(280, -1)
        results.add_css_class("panel")
        results.add_css_class("result")
        panels.append(results)
        results.append(label("Channel comparison", "section-title"))
        self.headline = label("", "result-title")
        self.reason = label()
        results.append(self.headline)
        results.append(self.reason)
        self.home_shortcut = button("Go to home radio selection", lambda *_: self.home.grab_focus())
        self.home_shortcut.set_halign(Gtk.Align.START)
        results.append(self.home_shortcut)
        self.score_title = label("Overlap points", "channel")
        results.append(self.score_title)
        self.rows = box(4)
        results.append(self.rows)
        self.details = label("", "footnote")
        results.append(self.details)
        self.action_hint = label("", "footnote")
        results.append(self.action_hint)
        exports = flow(2)
        exports.set_halign(Gtk.Align.START)
        add_to_flow(exports, self.plan_button)
        add_to_flow(exports, self.export_button)
        results.append(exports)

        def arrange():
            side_by_side = scroll.get_hadjustment().get_page_size() >= 760
            if side_by_side:
                page.remove_css_class("compact")
            else:
                page.add_css_class("compact")
            panels.set_orientation(Gtk.Orientation.HORIZONTAL if side_by_side else Gtk.Orientation.VERTICAL)
            panels.set_homogeneous(side_by_side)
            panels.reorder_child_after(settings if side_by_side else results, None)
            return False

        # GTK finishes its allocation before we reflow its children.
        scroll.get_hadjustment().connect("changed", lambda *_: GLib.idle_add(arrange))
        method = Gtk.Expander(label="How the score is calculated")
        explanation = label("Each neighboring radio contributes its signal quality (0–100) multiplied by the fraction of its modeled 20 MHz band overlapping the candidate. The planner tests every selected channel. Lower scores indicate less modeled overlap. Unknown widths are assumed to be 20 MHz. Airtime, interference from other devices and throughput are not measured. Home radio identifiers stay in memory. Exports contain only aggregate results.")
        inset(explanation, 8)
        method.set_child(explanation)
        page.append(method)
        self.set_survey(self.survey)
        self.timer = GLib.timeout_add_seconds(5, self.check_age)
        self.connect("close-request", self.closing)

    def closing(self, *_):
        self.request += 1
        GLib.source_remove(self.timer)
        return False

    def notice(self, text=""):
        self.message.set_text(text)
        self.message.set_visible(bool(text))

    def set_survey(self, survey, note=""):
        self.generation += 1
        self.request += 1
        self.read_button.set_sensitive(True)
        self.updating = True
        previous = self.survey
        old_key = self.own_key() if hasattr(self, "keys") else None
        self.survey = survey
        self.keys = [None, ""] + [r.key for r in survey.radios]
        names = ["Choose a radio…", "Home radio is absent"] + [
            f"{r.label} · ch {r.channel}" + (f" · {r.key}" if survey.source == "NetworkManager" else "")
            + (" · connected" if r.connected else "") for r in survey.radios]
        self.home.set_model(Gtk.StringList.new(names))
        same_live = previous.source == survey.source == "NetworkManager"
        chosen = "home" if survey.source == "example" else old_key if same_live and old_key in self.keys else None
        self.home.set_selected(self.keys.index(chosen))
        if not same_live:
            self.current.set_selected(0)
            keep = self.before.point["allowed_channels"] if self.before and self.before.point["source"] == survey.source else ()
            for ch, tick in self.allowed.items():
                tick.set_active((survey.source == "example" and ch in (1, 6, 11)) or ch in keep)
        source = {"example": "Example survey  ·  fictional radios", "manual": "Manual survey  ·  entered on this device",
                  "NetworkManager": "Local survey  ·  NetworkManager cache"}[survey.source]
        self.other_connection = (survey.source == "NetworkManager" and bool(survey.active_other_bands)
                                 and not any(r.connected for r in survey.radios))
        if self.other_connection:
            names = ["another Wi-Fi band" if band == "other" else band for band in survey.active_other_bands]
            bands = " and ".join(names) if len(names) < 3 else ", ".join(names[:-1]) + " and " + names[-1]
            source += f"\nThis computer is connected on {bands}."
        self.source_label.set_text(source)
        self.notice(note)
        self.updating = False
        self.report = None
        self.refresh()

    def own_key(self):
        i = self.home.get_selected()
        return self.keys[i] if i < len(self.keys) else None

    def check_age(self):
        if self.survey.source != "example":
            self.refresh()
        return True

    def refresh(self, *_):
        if self.updating:
            return
        own = self.own_key()
        self.manual_current.set_visible(own == "")
        report = compare(self.survey, [ch for ch, w in self.allowed.items() if w.get_active()],
                         own, self.current.get_selected() or None, clock())
        if report == self.report:
            return
        self.report = report
        while child := self.rows.get_first_child():
            self.rows.remove(child)
        ranked = report["status"] == "ranked"
        self.plan_button.set_sensitive(ranked)
        self.export_button.set_sensitive(ranked)
        self.score_title.set_visible(ranked)
        if ranked:
            preferred = report["preferred_channel"]
            winners = report["best_channels"]
            current = report["current_channel"]
            if len(winners) == len(report["scores"]) and len(winners) > 1:
                head = "All selected channels tie"
            elif preferred == current:
                head = f"Keep channel {current}"
            else:
                head = f"Channel {preferred}"
            delta = report["reduction_twentieths"]
            if len(report["scores"]) == 1:
                why = "Only one supported channel is selected."
            elif len(winners) > 1:
                why = "Tied lowest: channels " + ", ".join(map(str, winners)) + "."
            else:
                why = "Lowest modeled overlap among your selected channels."
            if delta is not None and delta > 0:
                why += f" {points(delta)} points below current channel {current}."
            elif current is not None and delta is None:
                why += f" Current channel {current} is outside the selected set."
            elif current is None:
                why += " Current channel is unknown."
            peak = max(entry["score_twentieths"] for entry in report["scores"]) or 1
            for entry in report["scores"]:
                ch, score = entry["channel"], entry["score_twentieths"]
                row = box(6, horizontal=True)
                ch_label = label(f"Ch {ch:>2}")
                ch_label.set_width_chars(5)
                row.append(ch_label)
                meter = Gtk.ProgressBar(fraction=score / peak, hexpand=True, valign=Gtk.Align.CENTER)
                name_control(meter, f"Channel {ch}, {points(score)} overlap points")
                row.append(meter)
                value = label(points(score), "channel")
                value.set_width_chars(6)
                value.set_xalign(1)
                row.append(value)
                self.rows.append(row)
        else:
            head, why = STATUSES[report["status"]]
            if self.other_connection and report["status"] == "choose_home":
                why = ("This planner compares 2.4 GHz radios. Under Home access point, choose your router’s "
                       "2.4 GHz radio. If it is missing, choose Home radio is absent.")
            if self.other_connection and report["status"] == "no_observations":
                why = ("This planner compares 2.4 GHz radios. Read again after the local cache refreshes, "
                       "or enter a 2.4 GHz survey manually.")
        self.headline.set_text(head)
        self.reason.set_text(why)
        self.home_shortcut.set_visible(self.other_connection and report["status"] == "choose_home")
        c = report["counts"]
        notes = [f"{c['neighbors']} fresh neighboring radio{'s' if c['neighbors'] != 1 else ''}" if self.survey.source != "example" else f"{c['neighbors']} example neighbors"] if own is not None else []
        for key, caption in (("expired", "older than 5 min"), ("unknown_age", "unknown age"),
                             ("unknown_width", "assumed 20 MHz"), ("other_width", "non-20 MHz"),
                             ("other_band", "outside 2.4 GHz"), ("unreadable", "unreadable")):
            if c[key]:
                notes.append(f"{c[key]} {caption}")
        self.details.set_text(" · ".join(notes))
        hint = ""
        if ranked:
            if self.survey.source == "example":
                hint = "Example only. Read local Wi-Fi or enter observations to plan your own router."
            elif c["unknown_width"]:
                hint = "Check neighbor widths if possible. An unreported width is modeled as 20 MHz and can change the ranking."
            elif report["reduction_twentieths"]:
                hint = f"To try this result, set the 2.4 GHz radio to 20 MHz and channel {report['preferred_channel']} in your router."
        self.action_hint.set_text(hint)
        self.action_hint.set_visible(bool(hint))

    def read_wifi(self, *_, review_window=None):
        self.request += 1
        token = self.request
        self.read_button.set_sensitive(False)
        self.notice("Reading the local Wi-Fi cache…")

        def worker():
            try:
                survey, note = load_survey(), ""
            except RuntimeError as exc:
                survey, note = Survey("NetworkManager", ()), str(exc)
            def done():
                if self.request == token:
                    self.set_survey(survey, note)
                    if review_window is not None and self.history_window is review_window:
                        if self.before and self.own_key() is None and self.before.home_key in self.keys[2:]:
                            self.home.set_selected(self.keys.index(self.before.home_key))
                        self.render_history(note)
                return False
            GLib.idle_add(done)
        threading.Thread(target=worker, daemon=True).start()

    def manual_dialog(self, *_):
        dialog = Gtk.Dialog(title="Enter observations", transient_for=self, modal=True)
        self.active_dialog = dialog
        dialog.set_default_size(min(460, max(310, self.get_width() - 16)), 320)
        dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
        dialog.add_button("Use observations", Gtk.ResponseType.OK)
        content = dialog.get_content_area()
        inset(content, 14)
        content.set_spacing(7)
        content.append(label("Enter one 20 MHz radio per line, including your home radio if observed."))
        content.append(label("Use channel, signal percentage, and optional age in seconds. For example, 6, 75, 20.", "footnote"))
        text = Gtk.TextView(monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR)
        name_control(text, "Radio observations", "Enter one 20 MHz radio per line: channel, signal percentage, and optionally age in seconds.")
        scroll = Gtk.ScrolledWindow(vexpand=True, min_content_height=90)
        scroll.set_child(text)
        content.append(scroll)
        error = label()
        content.append(error)

        def response(_, response_id):
            if response_id == Gtk.ResponseType.OK:
                buf = text.get_buffer()
                try:
                    survey = manual(buf.get_text(*buf.get_bounds(), True), clock())
                except ValueError as exc:
                    error.set_text(str(exc))
                    return
                self.set_survey(survey)
            dialog.destroy()
            self.active_dialog = None
        dialog.connect("response", response)
        dialog.present()

    def show_history(self, *_):
        if self.history_window:
            self.history_window.present()
            return
        dialog = Gtk.Dialog(title="Before and after", transient_for=self, modal=True)
        dialog.set_default_size(min(455, max(310, self.get_width()-16)), min(585, max(390, self.get_height()-30)))
        dialog.add_button("Close", Gtk.ResponseType.CLOSE)
        self.history_window = dialog
        scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True)
        self.history_scroll = scroll
        self.history_body = box(10)
        inset(self.history_body, 14)
        scroll.set_child(self.history_body)
        dialog.get_content_area().append(scroll)
        def close(*_):
            self.history_window = None
            dialog.destroy()
        dialog.connect("response", close)
        def closing_dialog(*_):
            close()
            return True
        dialog.connect("close-request", closing_dialog)
        self.render_history()
        dialog.present()

    def history_args(self):
        return (self.survey, [ch for ch, w in self.allowed.items() if w.get_active()],
                self.own_key(), self.current.get_selected() or None, clock(), self.generation)

    def render_history(self, notice=""):
        body = self.history_body
        while child := body.get_first_child():
            body.remove(child)
        self.history_message = label(notice, "footnote")
        self.history_message.set_visible(bool(notice))
        if self.paired:
            lines = comparison_lines(self.paired)
            summary = label(lines[0], "section-title")
            summary.set_focusable(True)
            body.append(summary)
            body.append(label(lines[1], "footnote"))
            for index, line in enumerate(lines[2:], start=2):
                body.append(label(line, "channel" if index in (2, 3) else None))
            save = flow(2)
            for ext in ("txt", "json"):
                add_to_flow(save, button(f"Save comparison (.{ext})…", lambda _, fmt=ext: self.save(fmt, paired=True)))
            body.append(save)
        else:
            before = self.before
            if before:
                p = before.point
                body.append(label(f"Before · channel {p['current_channel']}", "section-title"))
                body.append(label(f"{points(p['current_score_twentieths'])} overlap points · recommended channel {p['recommended_channel']}"))
                body.append(label("Take the next survey from the same location after checking or changing your router."))
                caption = "Read local cache again" if p["source"] == "NetworkManager" else "Enter after survey…"
                def reread(source_button):
                    if p["source"] == "NetworkManager":
                        source_button.set_sensitive(False)
                        capture_button.set_sensitive(False)
                        if available:
                            confirmed.set_sensitive(False)
                        self.history_message.set_text("Reading the local Wi-Fi cache…")
                        self.history_message.set_visible(True)
                        self.read_wifi(review_window=self.history_window)
                    else:
                        self.history_window.response(Gtk.ResponseType.CLOSE)
                        self.manual_dialog()
            else:
                body.append(label("Keep a before survey", "section-title"))
                body.append(label("Capture the current channel and modeled overlap before changing your 2.4 GHz router. The before reading stays in this session."))
            def capture():
                return take_after(before, *self.history_args()) if before else take_before(*self.history_args())
            try:
                capture()
                available = True
            except ValueError as exc:
                available = False
                body.append(label(str(exc), "footnote"))
            if before:
                body.append(button(caption, reread))
            def accept(_):
                try:
                    record = capture()
                except ValueError as exc:
                    self.render_history(str(exc))
                    return
                if before:
                    self.paired = record
                    self.history_button.set_label("Review comparison…")
                else:
                    self.before = record
                    self.history_button.set_label("Check after survey…")
                self.render_history()
            capture_button = button("Compare surveys" if before else "Keep before survey", accept)
            if before and available:
                confirmed = Gtk.CheckButton(label="Same router and location")
                confirmed.connect("toggled", lambda w: capture_button.set_sensitive(w.get_active()))
                body.append(confirmed)
            capture_button.set_sensitive(available and not before)
            body.append(capture_button)
        body.append(self.history_message)
        if self.before:
            def clear(_):
                self.before = self.paired = None
                self.history_button.set_label("Before and after…")
                self.render_history()
            body.append(button("Clear saved comparison", clear))
        if self.paired:
            # A removed Compare button can transfer focus to the save controls below the result.
            def focus_summary():
                if self.history_window and summary.get_root():
                    summary.grab_focus()
                    self.history_scroll.get_vadjustment().set_value(0)
                return False
            GLib.idle_add(focus_summary)

    def save(self, file_format, paired=False):
        self.refresh()
        if (paired and not self.paired) or (not paired and self.report["status"] != "ranked"):
            return
        report = self.paired if paired else self.report
        readable = file_format == "txt"
        title = "Save readable channel plan" if readable else "Export aggregate channel data"
        if paired:
            title = "Save before-and-after comparison"
        chooser = Gtk.FileChooserNative.new(title, self.history_window if paired else self, Gtk.FileChooserAction.SAVE, "Save", "Cancel")
        self.active_dialog = chooser
        suffix = "wifi-channel-plan.txt" if readable else "wifi-channel-report.json"
        if paired:
            chooser.set_current_name("wifi-before-after." + file_format)
        else:
            chooser.set_current_name(("example-" if report["source"] == "example" else "") + suffix)
        file_filter = Gtk.FileFilter()
        file_filter.set_name("Plain text (.txt)" if readable else "JSON data (.json)")
        file_filter.add_pattern("*." + file_format)
        chooser.add_filter(file_filter)

        def response(_, answer):
            if answer == Gtk.ResponseType.ACCEPT:
                file = chooser.get_file()
                path = file.get_path() if file else None
                try:
                    if not path:
                        raise ValueError("Choose a local file.")
                    self.refresh()
                    if paired:
                        export_comparison(path, report, file_format)
                        self.history_message.set_text("Saved the before-and-after comparison.")
                        self.history_message.set_visible(True)
                    elif self.report != report:
                        self.notice("The survey changed while saving. Review the current comparison and save it again.")
                    else:
                        export_to(path, report, file_format)
                        self.notice("Saved the readable channel plan." if readable else "Saved the aggregate JSON report.")
                except (OSError, ValueError):
                    msg = "Could not save the report. Choose a writable local file."
                    if paired:
                        self.history_message.set_text(msg)
                        self.history_message.set_visible(True)
                    else:
                        self.notice(msg)
            chooser.destroy()
            self.active_dialog = None
        chooser.connect("response", response)
        chooser.show()


class Application(Gtk.Application):
    def __init__(self):
        super().__init__(application_id="org.missionlab.HomeWifiPlanner", flags=Gio.ApplicationFlags.FLAGS_NONE)

    def do_activate(self):
        window = self.get_active_window()
        if not window:
            style = Gtk.CssProvider()
            style.load_from_path(str(Path(__file__).with_name("style.css")))
            Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), style, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
            window = Planner(self)
        window.present()


if __name__ == "__main__":
    sys.exit(Application().run(sys.argv))
