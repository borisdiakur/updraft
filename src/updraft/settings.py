from dataclasses import dataclass

from .constants import SETTINGS_SCHEMA_VERSION


@dataclass
class Settings:
    master_enabled: bool = True
    thermals_enabled: bool = True
    thermal_strength_mps: float = 2.0
    thermal_gate_mode: str = "automatic"
    thermal_placement_bias_enabled: bool = True
    force_per_mps_n: float = 290.0
    force_maximum_normal_n: float = 1500.0
    force_minimum_agl_m: float = 50.0
    force_core_edge_fade_start_m: float = 180.0
    force_sink_strength_fraction: float = 0.35
    force_normal_ramp_n_per_second: float = 1800.0
    force_roll_sample_half_span_m: float = 40.0
    force_roll_moment_per_mps_nm: float = 1000.0
    force_maximum_roll_moment_nm: float = 1500.0
    force_roll_ramp_nm_per_second: float = 1500.0
    force_roll_calibration_moment_nm: float = 2500.0
    force_roll_calibration_duration_seconds: float = 0.20
    force_climb_limit_fpm: float = 900.0
    force_climb_limit_fade_fpm: float = 250.0

    cloud_thermals_enabled: bool = True
    # How much stronger a cloud-marked thermal is than a blue one.
    cloud_thermal_strength_multiplier: float = 1.6
    # Share of qualifying clouds that actually work. Real cumulus fields
    # contain dead clouds, so this is deliberately below 1.0.
    cloud_thermal_frequency: float = 0.80
    cloud_thermal_storms_enabled: bool = True

    wave_force_enabled: bool = True
    wave_strength_mps: float = 4.0
    wave_force_per_mps_n: float = 290.0
    wave_force_maximum_normal_n: float = 1800.0
    wave_force_normal_ramp_n_per_second: float = 500.0
    wave_force_gate_close_ramp_n_per_second: float = 4000.0
    wave_rotor_enabled: bool = True
    wave_rotor_strength_fraction: float = 0.40

    lenticular_clouds_enabled: bool = True

    # Shows development-only controls and diagnostics. Edit the settings
    # file by hand to change it; the control panel never does.
    dev_mode: bool = False

    THERMAL_STRENGTH_MIN_MPS = 0.0
    THERMAL_STRENGTH_MAX_MPS = 6.0
    WAVE_STRENGTH_MIN_MPS = 0.0
    WAVE_STRENGTH_MAX_MPS = 6.0
    THERMAL_GATE_MODES = ("automatic", "always_allow", "manual_only")

    def validate(self):
        self.master_enabled = bool(self.master_enabled)
        self.thermals_enabled = bool(self.thermals_enabled)
        self.thermal_strength_mps = self.clamp_float(
            self.thermal_strength_mps,
            2.0,
            0.0,
            6.0,
        )
        if self.thermal_gate_mode not in self.THERMAL_GATE_MODES:
            self.thermal_gate_mode = "automatic"
        self.thermal_placement_bias_enabled = bool(
            self.thermal_placement_bias_enabled
        )
        self.force_per_mps_n = self.clamp_float(
            self.force_per_mps_n,
            290.0,
            10.0,
            1000.0,
        )
        self.force_maximum_normal_n = self.clamp_float(
            self.force_maximum_normal_n,
            1500.0,
            100.0,
            5000.0,
        )
        self.force_minimum_agl_m = self.clamp_float(
            self.force_minimum_agl_m,
            50.0,
            10.0,
            500.0,
        )
        self.force_core_edge_fade_start_m = self.clamp_float(
            self.force_core_edge_fade_start_m,
            180.0,
            0.0,
            219.0,
        )
        self.force_sink_strength_fraction = self.clamp_float(
            self.force_sink_strength_fraction,
            0.35,
            0.0,
            1.0,
        )
        self.force_normal_ramp_n_per_second = self.clamp_float(
            self.force_normal_ramp_n_per_second,
            1800.0,
            100.0,
            10000.0,
        )
        self.force_roll_sample_half_span_m = self.clamp_float(
            self.force_roll_sample_half_span_m,
            40.0,
            5.0,
            100.0,
        )
        self.force_roll_moment_per_mps_nm = self.clamp_float(
            self.force_roll_moment_per_mps_nm,
            1000.0,
            0.0,
            5000.0,
        )
        self.force_maximum_roll_moment_nm = self.clamp_float(
            self.force_maximum_roll_moment_nm,
            1500.0,
            100.0,
            10000.0,
        )
        self.force_roll_ramp_nm_per_second = self.clamp_float(
            self.force_roll_ramp_nm_per_second,
            1500.0,
            100.0,
            10000.0,
        )
        self.force_roll_calibration_moment_nm = self.clamp_float(
            self.force_roll_calibration_moment_nm,
            2500.0,
            100.0,
            10000.0,
        )
        self.force_roll_calibration_duration_seconds = self.clamp_float(
            self.force_roll_calibration_duration_seconds,
            0.20,
            0.02,
            1.0,
        )
        self.force_climb_limit_fpm = self.clamp_float(
            self.force_climb_limit_fpm,
            900.0,
            200.0,
            3000.0,
        )
        self.force_climb_limit_fade_fpm = self.clamp_float(
            self.force_climb_limit_fade_fpm,
            250.0,
            50.0,
            2000.0,
        )

        self.cloud_thermals_enabled = bool(self.cloud_thermals_enabled)
        self.cloud_thermal_strength_multiplier = self.clamp_float(
            self.cloud_thermal_strength_multiplier,
            1.6,
            1.0,
            2.5,
        )
        self.cloud_thermal_storms_enabled = bool(
            self.cloud_thermal_storms_enabled
        )
        self.cloud_thermal_frequency = self.clamp_float(
            self.cloud_thermal_frequency,
            0.80,
            0.0,
            1.0,
        )

        self.wave_force_enabled = bool(self.wave_force_enabled)
        self.wave_strength_mps = self.clamp_float(
            self.wave_strength_mps,
            1.0,
            self.WAVE_STRENGTH_MIN_MPS,
            self.WAVE_STRENGTH_MAX_MPS,
        )
        self.wave_force_per_mps_n = self.clamp_float(
            self.wave_force_per_mps_n,
            290.0,
            10.0,
            1000.0,
        )
        self.wave_force_maximum_normal_n = self.clamp_float(
            self.wave_force_maximum_normal_n,
            900.0,
            100.0,
            3000.0,
        )
        self.wave_force_normal_ramp_n_per_second = self.clamp_float(
            self.wave_force_normal_ramp_n_per_second,
            900.0,
            100.0,
            10000.0,
        )
        self.wave_force_gate_close_ramp_n_per_second = self.clamp_float(
            self.wave_force_gate_close_ramp_n_per_second,
            4000.0,
            500.0,
            20000.0,
        )
        self.wave_rotor_enabled = bool(self.wave_rotor_enabled)
        self.wave_rotor_strength_fraction = self.clamp_float(
            self.wave_rotor_strength_fraction,
            0.40,
            0.0,
            1.0,
        )
        self.lenticular_clouds_enabled = bool(
            self.lenticular_clouds_enabled
        )
        self.dev_mode = self.dev_mode is True

    def clamp_float(self, value, default, minimum, maximum):
        try:
            value = float(value)
        except (TypeError, ValueError):
            value = default
        return max(minimum, min(value, maximum))

    def reset_to_defaults(self):
        defaults = Settings()
        dev_mode = self.dev_mode
        for name, value in defaults.__dict__.items():
            setattr(self, name, value)
        self.dev_mode = dev_mode

    def to_dict(self):
        return {
            "schema_version": SETTINGS_SCHEMA_VERSION,
            **{name: value for name, value in self.__dict__.items()},
        }

    def load_from_dict(self, data):
        if not isinstance(data, dict):
            raise ValueError("Settings file does not contain an object.")
        if data.get("schema_version") != SETTINGS_SCHEMA_VERSION:
            raise ValueError(
                "Unsupported settings schema version: "
                f"{data.get('schema_version')}"
            )
        for name in self.__dict__:
            if name in data:
                setattr(self, name, data[name])
        self.validate()