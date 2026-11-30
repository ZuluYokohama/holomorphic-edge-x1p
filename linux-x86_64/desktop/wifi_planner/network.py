"""Read NetworkManager's local discovery cache. No scan, connection or router writes."""
from dataclasses import replace
import re
import unicodedata

from gi.repository import Gio, GLib
from model import Radio, Survey, channel_for_frequency


NM = "org.freedesktop.NetworkManager"
ROOT = "/org/freedesktop/NetworkManager"
PROPERTIES = "org.freedesktop.DBus.Properties"
MAC = re.compile(r"(?:[0-9A-F]{2}:){5}[0-9A-F]{2}")


def active_band(mhz):
    if type(mhz) is not int or mhz <= 0:
        return None
    if 2400 <= mhz <= 2500:
        return "2.4 GHz"
    if 4900 <= mhz < 5925:
        return "5 GHz"
    if 5925 <= mhz <= 7125:
        return "6 GHz"
    return "other"


def decode_radio(props, connected):
    channel = channel_for_frequency(props["Frequency"])
    if channel is None:
        return None
    key = props["HwAddress"].upper()
    if not MAC.fullmatch(key):
        raise ValueError("Missing radio identity")
    ssid = bytes(props["Ssid"]).decode("utf-8", "replace")
    name = "".join(char if unicodedata.category(char)[0] != "C" else "�" for char in ssid).strip()
    seen = props.get("LastSeen", -1)
    return Radio(key, name or "Hidden network", channel, props["Strength"],
                 None if seen < 0 else seen, props.get("Bandwidth") or None, connected)


def load_survey():
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)

        def call(path, interface, method, args=None):
            return bus.call_sync(NM, path, interface, method, args, None,
                                 Gio.DBusCallFlags.NO_AUTO_START, 2000, None).unpack()[0]

        devices = call(ROOT, NM, "GetDevices")
        radios = {}
        wireless = 0
        missing = 0
        other = set()
        active_bands = set()
        for device in devices:
            kind = call(device, PROPERTIES, "Get", GLib.Variant("(ss)", (NM + ".Device", "DeviceType")))
            if kind != 2:
                continue
            wireless += 1
            props = call(device, PROPERTIES, "GetAll", GLib.Variant("(s)", (NM + ".Device.Wireless",)))
            active = props.get("ActiveAccessPoint", "/")
            if active and active != "/" and active not in props["AccessPoints"]:
                # Some adapters omit their active AP from their cached neighbor list.
                try:
                    frequency = call(active, PROPERTIES, "Get",
                                     GLib.Variant("(ss)", (NM + ".AccessPoint", "Frequency")))
                    active_bands.add(active_band(frequency))
                except GLib.Error:
                    pass
            for path in props["AccessPoints"]:
                try:
                    ap = call(path, PROPERTIES, "GetAll", GLib.Variant("(s)", (NM + ".AccessPoint",)))
                    if path == active:
                        active_bands.add(active_band(ap.get("Frequency")))
                    radio = decode_radio(ap, path == active)
                    if radio is None:
                        other.add(ap.get("HwAddress") or path)
                        continue
                    previous = radios.get(radio.key)
                    if previous is not None:
                        # A second adapter may have seen the same BSSID. Keep its most recent sample.
                        best = max((previous, radio), key=lambda r: (r.seen if r.seen is not None else -1, r.signal))
                        radio = replace(best, connected=previous.connected or radio.connected)
                    radios[radio.key] = radio
                except (GLib.Error, KeyError, ValueError, TypeError):
                    missing += 1
        if not wireless:
            raise RuntimeError("NetworkManager has no Wi-Fi adapter. Use manual entry or the example.")
        bands = () if "2.4 GHz" in active_bands else tuple(
            band for band in ("5 GHz", "6 GHz", "other") if band in active_bands)
        return Survey("NetworkManager", tuple(sorted(radios.values(), key=lambda r: (not r.connected, -r.signal, r.key))),
                      missing, len(other), bands)
    except GLib.Error as exc:
        raise RuntimeError("NetworkManager’s local Wi-Fi cache is unavailable. Check the Wi-Fi service or enter observations manually.") from exc
