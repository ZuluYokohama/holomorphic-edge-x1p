# Home Wi-Fi Planner 0.1.5

A local GTK4 desktop application for choosing a 20 MHz channel on a 2.4 GHz home router. Launch it with Ubuntu’s system Python and PyGObject.

```sh
/usr/bin/python3 -B wifi_planner.py
```

For a user-account installation with an application-menu entry, run this from the repository root:

```sh
/usr/bin/python3 -EsB desktop/wifi_planner/install_local.py
```

Then open **Home Wi-Fi Planner** from the application menu or run `~/.local/bin/home-wifi-planner`. The installer verifies the pinned 0.1.5 package and uses the existing system Python/GTK4. Its versioned release lives under `~/.local/share/mission-lab/home-wifi-planner/`. Repeated installation checks file types, permissions and contents; existing unmarked launchers or altered releases are refused. The helper accepts explicit prefix, bin and applications directories for staging. [Installation checks](qa-local-install-2.json)

The initial screen uses fictional radios. Choose **Read local Wi-Fi** for NetworkManager’s cached observations, including hidden access points, or **Enter manually** for one observed radio per line as `channel, signal percentage, age in seconds`. Age defaults to zero for a current manual observation. Select your own access point, then check the channels actually offered by your router at 20 MHz. If your home radio is absent, identify that explicitly and optionally enter its current channel. The desktop reads local data and leaves router settings under your control.

If the computer uses your router’s 5 GHz or 6 GHz radio, that active connection is outside this app’s 2.4 GHz survey. Identify the router’s separate 2.4 GHz radio before making a comparison. A matching network name alone does not establish radio identity.

If NetworkManager reports an active connection on 5 GHz, 6 GHz or another band, the survey explains which band the computer is using. Choose **Go to home radio selection** to reach **Home access point**, then select your router’s 2.4 GHz radio. If you cannot identify it in the list, use **Home radio is absent** only when you know it is absent. A shared network name alone cannot identify the router’s other radios. The band message stays on screen only and is omitted from exports. [NetworkManager wireless device interface](https://networkmanager.dev/docs/api/latest/gdbus-org.freedesktop.NetworkManager.Device.Wireless.html)

## Interpreting results

The planner enumerates every selected channel in 1–13. Each neighbor contributes its 0–100 signal quality multiplied by the fraction of a rectangular 20 MHz band shared with the candidate. Two centers 5 MHz apart overlap by 15/20. It sums integer signal × overlap in MHz, then divides by 20 for display. Channel 14 can appear as an observed neighbor at 2484 MHz. A tie retains the current channel when possible and otherwise displays the lowest-numbered tied choice. The comparison with the current channel requires it to be in the supported set. With the example, channels 1, 6 and 11 score 92, 97 and 24 respectively.

Live observations older than five minutes and those of unknown age are excluded. The window updates freshness while it is open. The home radio is excluded by its BSSID, so neighbors with the same network name still count. A fresh neighbor with a known non-20 MHz width blocks the recommendation. Unknown neighbor widths are assumed to be 20 MHz and counted in the result. Empty or entirely stale surveys yield no recommendation. Overlap does not measure airtime, interference from other devices or throughput.

Choose **Save plan (.txt)…** for a readable plan with the current and recommended channels, supported choices, overlap scores, survey limitations and instructions for using the result. Fictional examples are labeled in the report and in its suggested filename. Both save actions recheck the comparison before writing. If the ranking or its coverage changes while the chooser is open, review it and save again.

Choose **Export data (.json)…** for the same version 1 JSON schema as prior releases. The local JSON export contains the source type, channel settings, counts, scores and ties. Scores and reductions in the file are in twentieths of a point. Names, addresses, raw observations, paths and times are omitted. Network names and hardware addresses are held in memory for selection only. NetworkManager reports signal quality in percent and uses boot-relative seconds for its discovery timestamps. [NetworkManager access point interface](https://networkmanager.dev/docs/api/latest/gdbus-org.freedesktop.NetworkManager.AccessPoint.html)

## Check a channel change

1. At your usual Wi-Fi location, read local Wi-Fi or enter a manual survey. Identify the home radio and its current channel and select its supported 20 MHz channels. Choose **Before and after…**, then **Keep before survey**. Leave the app open.
2. Check or change the channel in your router settings. From the same location, choose **Check after survey…**. For a local survey, choose **Read local cache again**. If the dialog says the neighbors were last seen at or before the first capture, wait for NetworkManager to refresh its cache and then use that button again. The comparison stays open. If using manual entry, choose **Enter after survey…**, record newly observed radios with their actual ages, select your home radio, and reopen **Check after survey…**.
3. Confirm **Same router and location**, then choose **Compare surveys**. Both readings use the same source and set of supported channels. Local readings match the home radio by BSSID in memory and need a recent observation of the home radio and at least one neighbor after the first capture.
4. Read the before and after channel scores, how the original channel scored in the newer survey, the age of the oldest included neighbor, and how many radios each reading covered. Variation in the observed neighbors can affect the score even if the router keeps its original channel. A throughput or latency assessment requires separate measurements.

Save the comparison as readable text or JSON from its own window. Both exports contain aggregate measurements. The comparison JSON uses `home-wifi-planner/before-after/1`, with scores and signed changes in twentieths of a point. **Clear saved comparison** starts a new pair. Closing the application clears the readings held in memory.

## Build and verify

```sh
/usr/bin/python3 -B -m unittest -v test_planner test_comparison
./test-on-private-display.sh
./test-on-private-display.sh dbus-run-session -- /usr/bin/python3 -B test_accessibility.py
./build-deb.sh
dpkg-deb -I build/home-wifi-planner_0.1.5_all.deb
staging=$(mktemp -d)
dpkg-deb -x build/home-wifi-planner_0.1.5_all.deb "$staging"
"$staging/usr/bin/home-wifi-planner"
```

The architecture-independent package targets Ubuntu with Python 3.10+, GTK4 and PyGObject. NetworkManager is optional for manual and example surveys. The package includes a desktop launcher. Building and testing it in a temporary staging directory requires no administrative privileges.

The private-display helper uses Ubuntu’s cookie-protected `xvfb-run` and an installed `Xvfb`. When those commands are absent, it downloads the distribution’s `xvfb` package with APT, extracts it into a temporary directory and removes it after the test. This mode requires APT repository access, `dpkg-deb`, `xauth` and the Xvfb runtime libraries. For an offline run, point `WIFI_XVFB_DIR` at a previously extracted package tree containing `usr/bin/Xvfb` and `usr/bin/xvfb-run`. The helper also accepts a test command as arguments.

[Cycle 1 verification record](qa-cycle-1.json)

On a compact window, the comparison appears before the settings. The home and current-channel fields support Alt+H and Alt+C mnemonics when visible. Use Tab to reach each supported-channel checkbox and Space to toggle it. Both save buttons are in the comparison panel. The accessibility test uses the AT-SPI interface to inspect the running application in an isolated D-Bus session, and sends actual X11 key events on the private display. It requires the Ubuntu AT-SPI introspection bindings, X11's test extension library and `xwininfo`.

[Cycle 2 verification record](qa-cycle-2.json)

[Cycle 3 verification record](qa-cycle-3.json)

[Cycle 4 verification record and synthetic before/after example](qa-cycle-4.json)

[Cycle 5 verification record and local-cache retry preview](qa-cycle-5.json)

[Cycle 6 verification record and active-band preview](qa-cycle-6.json)
