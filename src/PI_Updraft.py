import traceback
from pathlib import Path

from XPPython3 import xp, xp_imgui

from .updraft.aircraft_state import AircraftState
from .updraft.constants import (
    AIRCRAFT_UPDATE_INTERVAL_SECONDS,
    PLUGIN_DESCRIPTION,
    PLUGIN_NAME,
    PLUGIN_SIGNATURE,
    SETTINGS_FILENAME,
)
from .updraft.cloud_radar import CloudRadar
from .updraft.force_backend import ForceBackend
from .updraft.lenticular_clouds import LenticularCloudRenderer
from .updraft.thermal_datarefs import ThermalDatarefs
from .updraft.settings import Settings
from .updraft.settings_store import load_settings, save_settings
from .updraft.terrain_state import TerrainState
from .updraft.thermal_map import ThermalMap
from .updraft.ui import ControlPanel
from .updraft.wave_map import WaveMap
from .updraft.weather_state import WeatherState


class PythonInterface:
    def __init__(self):
        self.Name = PLUGIN_NAME
        self.Sig = PLUGIN_SIGNATURE
        self.Desc = PLUGIN_DESCRIPTION

        self.menu_id = None
        self.control_window = None
        self.applied_extra_height_px = 0.0
        self.flight_loop_registered = False
        self.force_flight_loop_registered = False

        self.settings = Settings()
        self.settings_message = "Settings not yet saved."
        self.settings_file_path = Path(__file__).with_name(
            SETTINGS_FILENAME
        )

        self.aircraft_state = AircraftState()
        self.weather_state = WeatherState()
        self.terrain_state = TerrainState()
        self.thermal_map = ThermalMap()
        self.thermal_datarefs = ThermalDatarefs()
        self.wave_map = WaveMap()
        self.lenticular_cloud_renderer = LenticularCloudRenderer()
        self.cloud_radar = CloudRadar()
        self.force_backend = ForceBackend()
        self.control_panel = ControlPanel()
        self.true_heading_dataref = None
        self.subsystem_errors = {}

        self.toggle_window_command = None

    def XPluginStart(self):
        self.load_settings()
        self.aircraft_state.find_datarefs()
        self.force_backend.find_datarefs()

        self.true_heading_dataref = xp.findDataRef(
            "sim/flightmodel/position/true_psi"
        )
        self.aircraft_state.true_heading_degrees = 0.0

        self.terrain_state.create_probe()
        self.thermal_datarefs.register()

        self.menu_id = xp.createMenu(
            name=PLUGIN_NAME,
            parentMenuID=None,
            handler=self.menu_handler,
            refCon=None,
        )
        for label, refcon in (
            ("Open Updraft Control", "open_control"),
            # ("Run roll calibration pulse", "run_roll_calibration"),
        ):
            xp.appendMenuItem(
                menuID=self.menu_id,
                name=label,
                refCon=refcon,
            )

        screen_left, screen_top, _, _ = xp.getScreenBoundsGlobal()

        window_width = 460
        window_height = 540
        left_margin = 100
        top_margin = 80
        
        window_left = screen_left + left_margin
        window_top = screen_top - top_margin
        
        self.control_window = xp_imgui.Window(
            left=window_left,
            top=window_top,
            right=window_left + window_width,
            bottom=window_top - window_height,
            visible=0,
            draw=self.draw_control_window,
            refCon=None,
            decoration=xp.WindowDecorationRoundRectangle,
            layer=xp.WindowLayerFloatingWindows,
        )
        self.control_window.setTitle(PLUGIN_NAME)

        self.toggle_window_command = xp.createCommand(
            "updraft/toggle_control_window",
            "Updraft: Toggle control window",
        )
        xp.registerCommandHandler(
            self.toggle_window_command,
            self.toggle_control_window_command,
            1,
            None,
        )

        print("[Updraft] Plugin started!")

        return self.Name, self.Sig, self.Desc

    def XPluginStop(self):
        self.force_backend.clear("Force effects cleared: plugin stopped.")
        self.lenticular_cloud_renderer.clear()
        self.cloud_radar.stop()
        self.save_current_settings()
        self.unregister_flight_loop()
        self.terrain_state.destroy_probe()
        self.thermal_datarefs.unregister()

        if self.toggle_window_command is not None:
            xp.unregisterCommandHandler(
                self.toggle_window_command,
                self.toggle_control_window_command,
                1,
                None,
            )
            self.toggle_window_command = None

        if self.control_window is not None:
            self.control_window.delete()
            self.control_window = None

        if self.menu_id is not None:
            xp.clearAllMenuItems(self.menu_id)
            self.menu_id = None

        print("[Updraft] Plugin stopped")

    def XPluginEnable(self):
        self.cloud_radar.start()
        self.register_flight_loop()
        self.register_force_flight_loop()
        return 1

    def XPluginDisable(self):
        self.force_backend.clear("Force effects cleared: plugin disabled.")
        self.lenticular_cloud_renderer.clear()
        self.thermal_datarefs.clear()
        self.cloud_radar.stop()
        self.save_current_settings()
        self.unregister_flight_loop()

        if self.control_window is not None:
            xp.setWindowIsVisible(self.control_window.windowID, 0)

    def XPluginReceiveMessage(self, inFromWho, inMessage, inParam):
        pass

    def menu_handler(self, menu_refcon, item_refcon):
        if item_refcon == "open_control":
            xp.setWindowIsVisible(self.control_window.windowID, 1)
        elif item_refcon == "run_roll_calibration":
            self.force_backend.start_roll_calibration_pulse(
                self.aircraft_state,
                self.settings,
            )

    def register_flight_loop(self):
        if self.flight_loop_registered:
            return

        xp.registerFlightLoopCallback(
            self.flight_loop_callback,
            AIRCRAFT_UPDATE_INTERVAL_SECONDS,
            None,
        )
        self.flight_loop_registered = True

    def unregister_flight_loop(self):
        self.unregister_force_flight_loop()

        if not self.flight_loop_registered:
            return

        xp.unregisterFlightLoopCallback(
            self.flight_loop_callback,
            None,
        )
        self.flight_loop_registered = False

    def register_force_flight_loop(self):
        if self.force_flight_loop_registered:
            return

        xp.registerFlightLoopCallback(
            self.force_flight_loop_callback,
            -1.0,
            None,
        )
        self.force_flight_loop_registered = True

    def unregister_force_flight_loop(self):
        if not self.force_flight_loop_registered:
            return

        xp.unregisterFlightLoopCallback(
            self.force_flight_loop_callback,
            None,
        )
        self.force_flight_loop_registered = False

    def run_step(self, name, action, *args):
        """Run one subsystem so its failure cannot stop the others.

        An exception escaping a flight loop callback stops the callback,
        which used to freeze terrain scanning, thermals and wave
        assessment together. The first traceback per subsystem goes to
        XPPython3Log.txt; the panel keeps showing that it failed.
        """
        try:
            action(*args)
        except Exception as error:
            if name not in self.subsystem_errors:
                print(
                    f"[Updraft] {name} raised; other subsystems "
                    "keep running:"
                )
                traceback.print_exc()

            self.subsystem_errors[name] = f"{type(error).__name__}: {error}"
            return

        self.subsystem_errors.pop(name, None)

    def flight_loop_callback(
        self,
        elapsed_since_last_call,
        elapsed_since_last_loop,
        counter,
        refcon,
    ):
        self.run_step("aircraft state", self.aircraft_state.update)

        if self.true_heading_dataref is not None:
            self.aircraft_state.true_heading_degrees = (
                xp.getDataf(self.true_heading_dataref) % 360.0
            )

        self.run_step(
            "weather state",
            self.weather_state.update_if_due,
            self.aircraft_state.latitude,
            self.aircraft_state.longitude,
            self.aircraft_state.altitude_msl_m,
            self.aircraft_state.agl_m,
            elapsed_since_last_call,
        )
        self.run_step(
            "cloud radar",
            self.cloud_radar.update,
            self.aircraft_state.latitude,
            self.aircraft_state.longitude,
            elapsed_since_last_call,
        )
        self.run_step(
            "terrain state",
            self.terrain_state.update_if_due,
            self.aircraft_state.latitude,
            self.aircraft_state.longitude,
            self.aircraft_state.altitude_msl_m,
            elapsed_since_last_call,
        )

        if not self.aircraft_state.paused:
            self.run_step(
                "thermal map",
                self.thermal_map.update,
                self.aircraft_state.latitude,
                self.aircraft_state.longitude,
                self.aircraft_state.altitude_msl_m,
                self.terrain_state,
                self.weather_state,
                self.settings,
                elapsed_since_last_call,
                self.cloud_radar,
            )
            self.run_step(
                "wave map",
                self.wave_map.update,
                self.aircraft_state.latitude,
                self.aircraft_state.longitude,
                self.aircraft_state.altitude_msl_m,
                self.aircraft_state.agl_m,
                self.terrain_state,
                self.weather_state,
                elapsed_since_last_call,
            )

        self.run_step(
            "thermal datarefs",
            self.thermal_datarefs.publish,
            self.thermal_map,
            self.weather_state,
            self.settings,
        )
        self.run_step(
            "lenticular clouds",
            self.lenticular_cloud_renderer.update,
            self.wave_map,
            self.weather_state,
            self.settings,
            self.aircraft_state,
            self.control_panel.render_cloud_stack,
        )

        return AIRCRAFT_UPDATE_INTERVAL_SECONDS

    def force_flight_loop_callback(
        self,
        elapsed_since_last_call,
        elapsed_since_last_loop,
        counter,
        refcon,
    ):
        self.run_step("aircraft state", self.aircraft_state.update)
        self.run_step(
            "force backend",
            self.force_backend.update,
            self.aircraft_state,
            self.thermal_map,
            self.wave_map,
            self.settings,
            elapsed_since_last_call,
        )
        return -1.0

    def draw_control_window(self, window_id, refcon):
        self.settings.validate()
        self.control_panel.draw(
            self.settings,
            self.aircraft_state,
            self.thermal_map,
            self.wave_map,
            self.force_backend,
            self.cloud_radar,
            self.weather_state,
            self.get_effect_status(),
            self.settings_message,
            self.reset_settings,
            self.save_current_settings,
            self.load_settings,
            self.lenticular_cloud_renderer,
        )
        self.fit_control_window_height()

    def fit_control_window_height(self):
        """Grow the window for open sections and shrink it when closed."""
        delta = (
            self.control_panel.extra_height_px
            - self.applied_extra_height_px
        )

        if abs(delta) < 1.0:
            return

        left, top, right, bottom = xp.getWindowGeometry(
            self.control_window.windowID
        )
        xp.setWindowGeometry(
            self.control_window.windowID,
            left,
            top,
            right,
            int(bottom - delta),
        )
        self.applied_extra_height_px = self.control_panel.extra_height_px

    def get_effect_status(self):
        if self.subsystem_errors:
            failures = "; ".join(
                f"{name}: {error}"
                for name, error in sorted(self.subsystem_errors.items())
            )
            return (
                f"SUBSYSTEM FAILING ({failures}). Full traceback is in "
                "XPPython3Log.txt."
            )

        if not self.settings.master_enabled:
            return "All soaring effects are disabled."

        thermal_state = (
            "enabled"
            if self.settings.thermals_enabled
            else "disabled"
        )
        wave_state = (
            "enabled"
            if self.settings.wave_force_enabled
            else "disabled"
        )
        return (
            f"Candidate thermal force {thermal_state}: up to "
            f"{self.settings.thermal_strength_mps:.1f} m/s. "
            f"Wave force {wave_state}: up to "
            f"{self.settings.wave_strength_mps:.1f} m/s, gated by the wave "
            "environmental eligibility check and altitude extent."
        )

    def reset_settings(self):
        self.settings.reset_to_defaults()
        self.settings.validate()
        self.force_backend.clear(
            "Thermal and wave force disabled: settings reset."
        )
        self.settings_message = "Settings reset to defaults."

    def load_settings(self):
        self.settings_message = load_settings(
            self.settings,
            self.settings_file_path,
        )

    def save_current_settings(self):
        self.settings_message = save_settings(
            self.settings,
            self.settings_file_path,
        )

    def toggle_control_window_command(
        self,
        command_ref,
        phase,
        refcon,
    ):
        if phase != 0:
            return 1

        visible = xp.getWindowIsVisible(self.control_window.windowID)
        xp.setWindowIsVisible(
            self.control_window.windowID,
            0 if visible else 1,
        )
        return 1