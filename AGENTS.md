# AGENTS.md — Updraft AI Collaboration Guide

## Project purpose

`Updraft` is an X-Plane 12 / XPPython3 plugin for glider soaring assistance (thermals, mountain lee waves, lenticular clouds, and live diagnostic visualization). It is developed in WSL and deployed to a native Windows X-Plane installation.

The goal is believable, controllable soaring logic while preserving X-Plane base weather. Development is incremental and safety-first: assess and visualize first; keep safety gates intact when modifying force, weather read, or aircraft-facing layers.

## Environment

- Repository root: `Updraft`
- Development environment: WSL
- X-Plane Windows path: `C:\Games\X-Plane 12`
- WSL X-Plane path: `/mnt/c/Games/X-Plane 12`
- Plugin deployment destination: `/mnt/c/Games/X-Plane 12/Resources/plugins/PythonPlugins`
- XPPython3: 4.7.0
- Embedded Python: 3.12.2 (`imgui` installed in XPPython3 Python)
- Plugin log: `C:\Games\X-Plane 12\XPPython3Log.txt`

## Layout

- `src/PI_Updraft.py` — XPPython3 plugin entry point (`PythonInterface`), menu/commands, subsystem fault-isolated 0.25 s assessment loop, and per-frame (`-1.0`) force loop.
- `src/updraft/` — internal plugin modules and lenticular cloud particle assets in `clouds/` (`lenticular_*.obj/.pss/.png`).
  - `aircraft_state.py`, `weather_state.py`, `terrain_state.py`, `solar.py` — simulator state sampling.
  - `cloud_radar.py` — X-Plane `RADR` UDP cloud-grid client (`127.0.0.1:49000`).
  - `thermal_map.py` — cloud-marked and terrain/solar procedural thermal placement, drift, and lifecycle.
  - `wave_map.py` — regional terrain ridge detection, steady-wind gating, and lee-wave/rotor geometry.
  - `lenticular_clouds.py` — X-Plane OBJ instancing for lenticular wave clouds; each wave gets a main cloud and a dim companion of a different shape, picked at random from `LENTICULAR_CLOUD_NAMES` (expects assets under `Resources/plugins/PythonPlugins/updraft/clouds/`).
  - `thermal_datarefs.py` — read-only `updraft/thermals/*` datarefs (contract in the module docstring) so other plugins, e.g. BirdWorld, can read the active thermals.
  - `force_backend.py` — additive normal/axial force and roll-moment application (`fnrml_plug_acf`, `faxil_plug_acf`, `L_plug_acf`) with AGL, pause/replay, and climb-rate safety gates.
  - `ui.py` — ImGui diagnostic map and settings/calibration panel.
  - `settings.py`, `settings_store.py`, `constants.py` — configuration, persistence (`Updraft_settings.json`), and tuning constants.
- `tools/generate_lenticular_variants.py` — generates the `lenticular_<shape>.obj/.pss` cloud variants and their dim `lenticular_<shape>_second` companions; edit the generator, not the output.
- `assets/particles.af` — Affinity source artwork (not deployed to X-Plane).
- `tests/` — `unittest` suite covering solar geometry, settings persistence, `RADR` radar parsing, thermal/wave mapping, force safety gates, lenticular rendering, and plugin lifecycle.

## Tests

Run the unit test suite from the repository root:

```bash
python3 -m unittest discover -s tests
```

## Normal deployment

Copy `src/PI_Updraft.py` and `src/updraft/` into `/mnt/c/Games/X-Plane 12/Resources/plugins/PythonPlugins/`:

```bash
cp src/PI_Updraft.py "/mnt/c/Games/X-Plane 12/Resources/plugins/PythonPlugins/PI_Updraft.py"
cp -r src/updraft "/mnt/c/Games/X-Plane 12/Resources/plugins/PythonPlugins/"
```

Reload in X-Plane:

```text
Plugins → XPPython3 → Reload Scripts
```

Use a full X-Plane restart only after changing XPPython3/native plugins or when the simulator/plugin state is unstable.
