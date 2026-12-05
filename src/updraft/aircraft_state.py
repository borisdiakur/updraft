from XPPython3 import xp


class AircraftState:
    def __init__(self):
        self.datarefs = {}
        self.latitude = 0.0
        self.longitude = 0.0
        self.altitude_msl_m = 0.0
        self.agl_m = 0.0
        self.vertical_speed_fpm = 0.0
        self.roll_degrees = 0.0
        self.true_airspeed_mps = 0.0
        self.mass_kg = 0.0
        self.paused = False
        self.replay = False
        self.datarefs_ok = False
        self.optional_datarefs = {}

    def find_datarefs(self):
        dataref_names = {
            "latitude": "sim/flightmodel/position/latitude",
            "longitude": "sim/flightmodel/position/longitude",
            "altitude_msl_m": "sim/flightmodel/position/elevation",
            "agl_m": "sim/flightmodel/position/y_agl",
            "vertical_speed_fpm": "sim/flightmodel/position/vh_ind_fpm",
            "roll_degrees": "sim/flightmodel/position/phi",
            "paused": "sim/time/paused",
            "replay": "sim/operation/prefs/replay_mode",
        }
        self.datarefs = {
            name: xp.findDataRef(path)
            for name, path in dataref_names.items()
        }
        # Optional: a missing one falls back to a default rather than
        # stopping every aircraft-state read.
        self.optional_datarefs = {
            name: xp.findDataRef(path)
            for name, path in {
                "true_airspeed_mps": (
                    "sim/flightmodel/position/true_airspeed"
                ),
                "mass_kg": "sim/flightmodel/weight/m_total",
            }.items()
        }
        for name, dataref in self.optional_datarefs.items():
            if dataref is None:
                print(
                    f"[Updraft] Optional dataref {name} missing; "
                    "thermal force will use its fallback"
                )
        missing = [
            name for name, dataref in self.datarefs.items()
            if dataref is None
        ]
        self.datarefs_ok = not missing
        if missing:
            print("[Updraft] Missing datarefs: " + ", ".join(missing))
        else:
            print("[Updraft] Aircraft-status datarefs found")

    def update(self):
        self._update_optional()

        if not self.datarefs_ok:
            return
        self.latitude = xp.getDatad(self.datarefs["latitude"])
        self.longitude = xp.getDatad(self.datarefs["longitude"])
        self.altitude_msl_m = xp.getDatad(self.datarefs["altitude_msl_m"])
        self.agl_m = xp.getDataf(self.datarefs["agl_m"])
        self.vertical_speed_fpm = xp.getDataf(self.datarefs["vertical_speed_fpm"])
        self.roll_degrees = xp.getDataf(self.datarefs["roll_degrees"])
        self.paused = bool(xp.getDatai(self.datarefs["paused"]))
        self.replay = bool(xp.getDatai(self.datarefs["replay"]))

    def _update_optional(self):
        airspeed = self.optional_datarefs.get("true_airspeed_mps")
        mass = self.optional_datarefs.get("mass_kg")

        if airspeed is not None:
            self.true_airspeed_mps = max(0.0, xp.getDataf(airspeed))

        if mass is not None:
            self.mass_kg = max(0.0, xp.getDataf(mass))