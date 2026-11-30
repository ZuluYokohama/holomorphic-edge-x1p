# Home Wi-Fi Planner 0.1.2

A local GTK4 desktop application for choosing a 20 MHz channel on a 2.4 GHz home router. Launch it with Ubuntu’s system Python and PyGObject.

```sh
/usr/bin/python3 -B wifi_planner.py
```

The initial screen uses fictional radios. Choose **Read local Wi-Fi** for NetworkManager’s cached observations, including hidden access points, or **Enter manually** for one observed radio per line as `channel, signal percentage, age in seconds`. Age defaults to zero for a current manual observation. Select your own access point, then check the channels actually offered by your router at 20 MHz. If your home radio is absent, identify that explicitly and optionally enter its current channel. The desktop reads local data and leaves router settings under your control.

## Interpreting results

The planner enumerates every selected channel in 1–13. Each neighbor contributes its 0–100 signal quality multiplied by the fraction of a rectangular 20 MHz band shared with the candidate. Two centers 5 MHz apart overlap by 15/20. It sums integer signal × overlap in MHz, then divides by 20 for display. Channel 14 can appear as an observed neighbor at 2484 MHz. A tie retains the current channel when possible and otherwise displays the lowest-numbered tied choice. The comparison with the current channel requires it to be in the supported set. With the example, channels 1, 6 and 11 score 92, 97 and 24 respectively.

Live observations older than five minutes and those of unknown age are excluded. The window updates freshness while it is open. The home radio is excluded by its BSSID, so neighbors with the same network name still count. A fresh neighbor with a known non-20 MHz width blocks the recommendation. Unknown neighbor widths are assumed to be 20 MHz and counted in the result. Empty or entirely stale surveys yield no recommendation. Overlap does not measure airtime, interference from other devices or throughput.

Choose **Save plan (.txt)…** for a readable plan with the current and recommended channels, supported choices, overlap scores, survey limitations and instructions for using the result. Fictional examples are labeled in the report and in its suggested filename. Both save actions recheck the comparison before writing. If the ranking or its coverage changes while the chooser is open, review it and save again.

Choose **Export data (.json)…** for the same version 1 JSON schema as prior releases. The local JSON export contains the source type, channel settings, counts, scores and ties. Scores and reductions in the file are in twentieths of a point. Names, addresses, raw observations, paths and times are omitted. Network names and hardware addresses are held in memory for selection only. NetworkManager reports signal quality in percent and uses boot-relative seconds for its discovery timestamps. [NetworkManager access point interface](https://networkmanager.dev/docs/api/latest/gdbus-org.freedesktop.NetworkManager.AccessPoint.html)

## Build and verify

```sh
/usr/bin/python3 -B -m unittest -v test_planner
./test-on-private-display.sh
./test-on-private-display.sh dbus-run-session -- /usr/bin/python3 -B test_accessibility.py
./build-deb.sh
dpkg-deb -I build/home-wifi-planner_0.1.2_all.deb
staging=$(mktemp -d)
dpkg-deb -x build/home-wifi-planner_0.1.2_all.deb "$staging"
"$staging/usr/bin/home-wifi-planner"
```

The architecture-independent package targets Ubuntu with Python 3.10+, GTK4 and PyGObject. NetworkManager is optional for manual and example surveys. The package includes a desktop launcher. Building and testing it in a temporary staging directory requires no administrative privileges.

The private-display helper uses Ubuntu’s cookie-protected `xvfb-run` and an installed `Xvfb`. When those commands are absent, it downloads the distribution’s `xvfb` package with APT, extracts it into a temporary directory and removes it after the test. This mode requires APT repository access, `dpkg-deb`, `xauth` and the Xvfb runtime libraries. For an offline run, point `WIFI_XVFB_DIR` at a previously extracted package tree containing `usr/bin/Xvfb` and `usr/bin/xvfb-run`. The helper also accepts a test command as arguments.

[Cycle 1 verification record](qa-cycle-1.json)

On a compact window, the comparison appears before the settings. The home and current-channel fields support Alt+H and Alt+C mnemonics when visible. Use Tab to reach each supported-channel checkbox and Space to toggle it. Both save buttons are in the comparison panel. The accessibility test uses the AT-SPI interface to inspect the running application in an isolated D-Bus session, and sends actual X11 key events on the private display. It requires the Ubuntu AT-SPI introspection bindings, X11's test extension library and `xwininfo`.

[Cycle 2 verification record](qa-cycle-2.json)

[Cycle 3 verification record](qa-cycle-3.json)
