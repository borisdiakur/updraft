# Updraft

An X-Plane 12 plugin for glider soaring assistance, modeling convective thermals and mountain lee waves on top of X-Plane's own weather.

## Features

- **Cloud-marked thermals (X-Plane Weather Radar)**: Reads X-Plane 12's `RADR` UDP weather radar stream to place thermals beneath real convective clouds, scaled by cloud depth, base height, sun elevation, temperature, sky transmission, and wind drift.
- **Procedural blue thermals (fallback)**: When no suitable cumulus is present (or radar data is unavailable), places deterministic thermals using terrain slope, solar azimuth/elevation, and procedural microclimate noise.
- **Smooth thermal physics**: Gaussian core lift with smooth edge fade, outer sink rings (with sink cancellation where cloud streets/cores enclose the glider), wing-span roll moments when clipping thermal edges, and a climb-rate safety limiter.
- **Mountain lee waves & lenticular clouds**: Scans regional terrain downwind of ridges, checks wind steadiness and crosswind alignment, generates alternating lift/sink wave bands and optional turbulent rotor zones (lift upwind, sink downwind) under each wave crest, and can render 3D particle lenticular clouds downwind of active ridges.
- **Diagnostic radar & control panel**: In-sim ImGui window showing a heading-up map with wind barb, radar cloud overlay, thermal cores/sink rings/drift lines, wave scan progress, lee-wave bands, live force readouts, and calibration controls.

---

## Prerequisites

1. **X-Plane 12** (Windows, macOS, or Linux).
2. **XPPython3** (tested with XPPython3 4.7.0 / Python 3.12).
   - Download and install XPPython3 into `<X-Plane 12>/Resources/plugins/XPPython3/` following the [XPPython3 installation instructions](https://xppython3.readthedocs.io/).
3. **`imgui` Python package** (PyImgui) installed in XPPython3's Python environment:
   - In X-Plane, open **Plugins → XPPython3 → Pip Package Installer**, enter `imgui`, and install it.
   - Restart X-Plane (or reload scripts) after installing `imgui`.
4. **Local UDP port `49000` reachable** *(for cloud-marked thermals)*:
   - Updraft requests X-Plane's `RADR` weather-radar grid over loopback UDP (`127.0.0.1:49000`).
   - Keep X-Plane's UDP receive port at the default `49000` (**Settings → Network**) and ensure no local firewall blocks loopback UDP traffic.
   - If `RADR` replies are unavailable, Updraft continues working and automatically falls back to terrain-based blue thermals.

---

## Installation

1. Locate your X-Plane 12 `PythonPlugins` folder:
   ```text
   <X-Plane 12>/Resources/plugins/PythonPlugins/
   ```
   *(If `PythonPlugins` does not exist yet, create it or launch X-Plane once with XPPython3 installed.)*
2. Copy `src/PI_Updraft.py` and the `src/updraft` folder directly into `PythonPlugins/` so the result looks like this:
   ```text
   <X-Plane 12>/Resources/plugins/PythonPlugins/
   ├── PI_Updraft.py
   └── updraft/
       ├── __init__.py
       ├── aircraft_state.py
       ├── cloud_radar.py
       ├── clouds/
       │   ├── lenticular_<shape>.obj / .pss
       │   ├── lenticular_<shape>_second.obj / .pss
       │   └── lenticular_particle.png
       ├── constants.py
       ├── explain.py
       ├── force_backend.py
       ├── lenticular_clouds.py
       ├── lift_map.py
       ├── settings.py
       ├── settings_store.py
       ├── solar.py
       ├── terrain_state.py
       ├── thermal_datarefs.py
       ├── thermal_map.py
       ├── ui.py
       ├── wave_map.py
       └── weather_state.py
   ```

   Under `clouds/`, `<shape>` is one of `chain`, `cluster`, `comma`, `fragments`, `lump`, `pair`, `particle`, `ragged`, `satellite`, `stagger`, or `tandem` — 45 files in total.
3. Launch X-Plane 12 (or click **Plugins → XPPython3 → Reload Scripts** if X-Plane is already running).

---

## Updating

To update an existing installation, delete the old files first — copying over them leaves removed files behind, and a leftover entry point would still be loaded as a plugin:

1. Delete `PI_Updraft.py` (or `PI_SoaringTools.py`, from older versions) and the `updraft/` folder in `PythonPlugins/`.
2. Copy the new `PI_Updraft.py` and `updraft/` folder as described under Installation above, then launch X-Plane or reload scripts.

Your settings are kept either way: `Updraft_settings.json` is in `PythonPlugins/`, outside both.

---

## Usage

- **Open the control window**: Go to **Plugins → Updraft → Open Updraft Control**, or bind a key/joystick button to the command `updraft/toggle_control_window` (*"Updraft: Toggle control window"*).
- **Thermals**: Enabled by default (`Master enable` and `Enable candidate thermal force`). Adjust core lift maximum, cloud thermal multiplier, working cloud fraction, and thunderstorm modeling under **Settings**.
- **Lee Waves & Lenticular Clouds**: Enabled by default (`Enable wave force`, `Rotor zones under each wave`, `Rotor turbulence`, and `Show clouds for eligible lee waves` under **Settings**); forces only engage when flying near ridges in steady crosswinds.
- **Persistence**: Settings are saved to `<X-Plane 12>/Resources/plugins/PythonPlugins/Updraft_settings.json` when the plugin stops/disables or when you click **Save settings**.
- **Safety Gates**: All plugin forces are automatically suspended when the simulator is paused, in replay mode, or below `force_minimum_agl_m` (default `50 m` AGL). Thermal climb boost is smoothly tapered off by the climb safety limiter (default `900 fpm` cutoff).

---

## Troubleshooting

- **Plugin does not appear under Plugins → Updraft**:
  Check `<X-Plane 12>/XPPython3Log.txt`. If `ModuleNotFoundError: No module named 'imgui'` appears, install `imgui` via **Plugins → XPPython3 → Pip Package Installer**.
- **`Cloud radar: no RADR replies yet` in Settings**:
  Verify X-Plane's UDP receive port is `49000` in **Settings → Network** and that `127.0.0.1:49000` is not blocked.
- **Lenticular clouds do not load**:
  Verify the `lenticular_*.obj` and `.pss` files (including the `*_second` companions) and `lenticular_particle.png` are inside `<X-Plane 12>/Resources/plugins/PythonPlugins/updraft/clouds/`.

---

## License

Copyright (C) 2026 Boris Diakur

Updraft is free software licensed under the **GNU General Public License v3.0 (GPLv3)**. See [LICENSE](LICENSE) for the full license text.
