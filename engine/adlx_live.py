"""Hardened AMD ADLX live backend and read-only hardware smoke test.

The live path treats every driver call as fallible:
- Missing methods and rejected ADLX result codes become ProviderError with the
  call name, result name, and a suggested fix.
- Tuning profiles are preflighted before any write happens.
- A failed apply tries to restore factory settings and reports if that rollback
  also failed.
- The smoke test only uses Initialize/Terminate and read-only Get*/IsSupported*
  calls. It never calls ResetToFactory or any tuning/fan setter.
"""
from __future__ import annotations

import copy
import math
import os
import re
import time
import uuid

from .cards import resolve_card
from .safety import interp_curve, resolve_settings, sanitize_fan_curve

ADLX_RESULT_HINTS = {
    "ADLX_OK": "The driver accepted the call.",
    "ADLX_ALREADY_ENABLED": "The setting was already enabled.",
    "ADLX_ALREADY_INITIALIZED": "ADLX was already running.",
    "ADLX_FAIL": "The driver rejected the call without more detail. Update AMD Software: Adrenalin, close other GPU tuning tools, and retry.",
    "ADLX_INVALID_ARGS": "The driver rejected a value as out of range or invalid.",
    "ADLX_BAD_VER": "The ADLX runtime and driver versions do not match. Update AMD Software: Adrenalin and the amd-adlx package.",
    "ADLX_UNKNOWN_INTERFACE": "This driver does not expose that interface. Update AMD Software: Adrenalin.",
    "ADLX_TERMINATED": "ADLX was shut down before this call. Restart PulseTune.",
    "ADLX_ADL_INIT_ERROR": "ADLX could not connect to the AMD display driver. Update or reinstall AMD Software: Adrenalin, then restart Windows.",
    "ADLX_NOT_FOUND": "ADLX did not find the requested GPU or setting.",
    "ADLX_INVALID_OBJECT": "ADLX returned an invalid object. Restart PulseTune and run the smoke test again.",
    "ADLX_ORPHAN_OBJECTS": "ADLX was shut down with objects still in use. Restart PulseTune.",
    "ADLX_NOT_SUPPORTED": "This GPU or driver does not support that control.",
    "ADLX_PENDING_OPERATION": "Another tuning change is still in progress. Wait a few seconds and retry.",
    "ADLX_GPU_INACTIVE": "The selected GPU is inactive. Close tools that park the GPU or switch it to a hybrid power state, then retry.",
    "ADLX_GPU_IN_USE": "Another application is using this GPU setting. Close it and retry.",
    "ADLX_TIMEOUT_OPERATION": "The driver call timed out. Close other GPU tools and retry.",
    "ADLX_NOT_ACTIVE": "The requested feature is not active.",
    "ADLX_RESET_NEEDED": "The setting must be reset to factory defaults before this change.",
}

GENERIC_RESULT_HINT = (
    "Restart PulseTune and retry. If the error stays, update AMD Software: Adrenalin "
    "and run the read-only smoke test."
)
MISSING_CALL_HINT = (
    "The installed driver or amd-adlx package does not expose this function. "
    "Update AMD Software: Adrenalin and amd-adlx (py -m pip install -U amd-adlx), then restart Windows."
)
APPLY_CALL_HINT = (
    "The driver did not complete this tuning call. Check that AMD Software: Adrenalin "
    "is up to date and close other tuning tools, then run the read-only smoke test."
)
SENSOR_HINT = (
    "Close other GPU tools, update AMD Software: Adrenalin, then run the read-only "
    "smoke test (Safety page or 'py app.py --smoke-test'). Restart Windows if the reading stays missing."
)

SETTER_OK = {"ADLX_OK", "ADLX_ALREADY_ENABLED"}
RESET_OK = {"ADLX_OK"}


def adlx_result_name(adlx_module, result):
    """Return the ADLX_RESULT member name for a result value."""
    text = str(result)
    names = [name for name in re.findall(r"ADLX_[A-Z0-9_]+", text) if name != "ADLX_RESULT"]
    if names:
        return names[-1]
    enum = getattr(adlx_module, "ADLX_RESULT", None)
    if enum is not None:
        try:
            for attr in dir(enum):
                if attr.startswith("ADLX_") and getattr(enum, attr) == result:
                    return attr
        except Exception:
            pass
    return text or "UNKNOWN_RESULT"


def adlx_result_hint(name):
    return ADLX_RESULT_HINTS.get(name, GENERIC_RESULT_HINT)


class ProviderError(RuntimeError):
    """A live driver call is missing, rejected, or returned invalid data."""

    def __init__(self, message, *, stage=None, call=None, result=None, hint=None):
        super().__init__(message)
        self.stage = stage
        self.call = call
        self.result = result
        self.hint = hint


class ProviderUnavailable(ProviderError):
    """The live backend cannot start. Carries any checks collected before failure."""

    def __init__(self, message, *, checks=None, **kwargs):
        super().__init__(message, **kwargs)
        self.checks = list(checks or [])


def _parse_range(data, fallback_step):
    if not isinstance(data, dict):
        return None
    try:
        low = float(data["min_value"])
        high = float(data["max_value"])
        step = float(data.get("step") or fallback_step)
    except (KeyError, TypeError, ValueError):
        return None
    if not all(math.isfinite(v) for v in (low, high, step)):
        return None
    if high < low:
        low, high = high, low
    if step <= 0:
        step = float(fallback_step)
    if high <= low:
        return None
    return {"min": low, "max": high, "step": step}


def _range_text(rng):
    if not rng:
        return "range not reported"
    return f"{rng['min']:g} to {rng['max']:g}, step {rng['step']:g}"


def _number(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


class AdlxProvider:
    """Real hardware backend using AMD's official ADLX Python package.

    Pass ``adlx_module`` in tests to use a fake ADLX module. Pass
    ``tolerant=True`` when only a read-only diagnosis is needed: missing tuning
    or monitoring services are recorded instead of raising.
    """

    mode = "live"

    def __init__(self, adlx_module=None, tolerant=False):
        self._tolerant = bool(tolerant)
        self._ADLX = None
        self._helper = None
        self._closed = False
        self._checks = []
        self._write_calls = 0

        self._system = None
        self._gpu = None
        self._tuning = None
        self._pms = None
        self._gfx1 = None
        self._gfx2 = None
        self._power = None
        self._fan = None

        self._service_issues = {}
        self._capability_issues = {}
        self._manual_support = {}
        self._capabilities = {
            "temperature": False,
            "hotspot": False,
            "fan": False,
            "power": False,
            "clock": False,
            "voltage": False,
            "fps": False,
            "tuning": False,
            "auto_tune": False,
        }
        self._hotspot_seen = None
        self._last_sensor_issues = {}

        self._name = "AMD Radeon GPU"
        self._device_id = ""
        self._vram_mb = 8192
        self._board_power_w = None
        self._gpus_info = []
        self._adlx_version = ""
        self._package_version = ""
        self.tuning_blocked_reason = None

        self._ranges = {
            "clock": {"min": 2300.0, "max": 2950.0, "step": 25.0},
            "voltage": {"min": 900.0, "max": 1200.0, "step": 5.0},
            "power": {"min": -20.0, "max": 20.0, "step": 1.0},
            "fan": {"min": 0.0, "max": 100.0, "step": 1.0},
            "fan_temp": {"min": 30.0, "max": 100.0, "step": 1.0},
            "memory": {"min": 1700.0, "max": 1900.0, "step": 25.0},
        }
        self._stock = {
            "clock_mhz": 2635,
            "voltage_mv": 1150,
            "power_limit_pct": 0,
            "memory_clock_mhz": 1750,
        }
        self._stock_summary = {
            "max_clock_mhz": 2635,
            "clock_offset_mhz": 0,
            "voltage_mv": 1150,
            "voltage_offset_mv": 0,
            "power_limit_pct": 0,
            "fan_curve": None,
        }
        self._applied = copy.deepcopy(self._stock_summary)

        try:
            self._init_live(adlx_module)
        except ProviderUnavailable:
            self.close()
            raise
        except ProviderError as exc:
            self.close()
            raise ProviderUnavailable(
                str(exc),
                checks=self._checks,
                stage=exc.stage,
                call=exc.call,
                result=exc.result,
                hint=exc.hint,
            ) from exc
        except Exception as exc:
            self.close()
            raise ProviderUnavailable(
                f"ADLX setup failed unexpectedly: {type(exc).__name__}: {exc}",
                checks=self._checks,
                hint=GENERIC_RESULT_HINT,
            ) from exc

    # ----------------------------------------------------------- call safety
    def _diag(self, check_id, label, status, detail, hint=None):
        self._checks.append(
            {
                "id": check_id,
                "label": label,
                "status": status,
                "detail": str(detail),
                "hint": hint,
            }
        )

    def _missing_error(self, method, what, stage):
        return ProviderError(
            f"ADLX call is missing for {what}: '{method}' is not available in this driver or amd-adlx package. "
            f"{MISSING_CALL_HINT}",
            stage=stage,
            call=method,
            result="MISSING_METHOD",
            hint=MISSING_CALL_HINT,
        )

    def _require_callable(self, obj, method, what, *, stage, no_change=False):
        fn = getattr(obj, method, None) if obj is not None else None
        if callable(fn):
            return fn
        error = self._missing_error(method, what, stage)
        if no_change:
            error = ProviderError(
                str(error) + " No settings were changed.",
                stage=stage,
                call=method,
                result="MISSING_METHOD",
                hint=MISSING_CALL_HINT,
            )
        raise error

    def _invoke(self, obj, method, what, *args, stage="driver"):
        fn = self._require_callable(obj, method, what, stage=stage)
        try:
            return fn(*args)
        except ProviderError:
            raise
        except Exception as exc:
            raise ProviderError(
                f"ADLX call failed for {what}: '{method}' raised {type(exc).__name__}: {exc}. "
                f"{GENERIC_RESULT_HINT}",
                stage=stage,
                call=method,
                result="EXCEPTION",
                hint=GENERIC_RESULT_HINT,
            ) from exc

    def _try_value(self, obj, method, what, *args, cast=None):
        if obj is None:
            return None, f"{what} is not available (no ADLX interface)."
        try:
            value = self._invoke(obj, method, what, *args, stage="read")
        except ProviderError as exc:
            return None, str(exc)
        if value is None:
            return None, f"ADLX returned no value for {what} ({method})."
        if cast is not None:
            try:
                value = cast(value)
            except (TypeError, ValueError):
                return None, f"ADLX returned an invalid value for {what} ({method}): {value!r}."
        return value, None

    def _try_text(self, obj, method):
        value, _error = self._try_value(obj, method, method)
        if value is None:
            return ""
        return str(value)

    def _result_name(self, result):
        return adlx_result_name(self._ADLX, result)

    def _is_ok(self, result, allowed):
        return self._result_name(result) in allowed

    def _expect_ok(self, result, what, *, method=None, stage="tuning", allowed=SETTER_OK):
        name = self._result_name(result)
        if name in allowed:
            return
        hint = adlx_result_hint(name)
        raise ProviderError(
            f"ADLX rejected {what} ({method or what}): {name}. {hint}",
            stage=stage,
            call=method,
            result=name,
            hint=hint,
        )

    # --------------------------------------------------------------- startup
    def _init_live(self, adlx_module):
        if adlx_module is None:
            if os.name != "nt":
                raise ProviderUnavailable(
                    "The AMD ADLX runtime is available only on Windows. "
                    "Run the read-only smoke test on the Windows PC with the RX 6650 XT: py app.py --smoke-test",
                    hint="ADLX is AMD's driver interface and is installed with AMD Software: Adrenalin on Windows.",
                )
            try:
                from adlx import ADLX  # type: ignore
            except Exception as exc:
                raise ProviderUnavailable(
                    "The official 'amd-adlx' package is not installed or could not load. "
                    "On Windows run: py -m pip install -r requirements.txt. "
                    f"Detail: {type(exc).__name__}: {exc}",
                    hint="Use 64-bit Python 3.12 to 3.14 and install amd-adlx 1.0.4 or newer.",
                ) from exc
        else:
            ADLX = adlx_module
        self._ADLX = ADLX
        self._package_version = str(getattr(ADLX, "__version__", "") or "")

        try:
            self._helper = ADLX.ADLXHelper()
        except Exception as exc:
            raise ProviderUnavailable(
                f"Could not create the ADLX helper: {type(exc).__name__}: {exc}. "
                "Check the AMD driver installation.",
                hint="Reinstall AMD Software: Adrenalin and restart Windows.",
            ) from exc

        helper = self._helper
        result = self._invoke(helper, "Initialize", "ADLX startup", stage="initialize")
        init_name = self._result_name(result)
        if init_name not in ("ADLX_OK", "ADLX_ALREADY_INITIALIZED"):
            hint = adlx_result_hint(init_name)
            self._diag("adlx-init", "ADLX startup", "fail", f"Initialize returned {init_name}.", hint)
            raise ProviderUnavailable(
                f"ADLX could not start ({init_name}). {hint}",
                checks=self._checks,
                stage="initialize",
                call="Initialize",
                result=init_name,
                hint=hint,
            )
        self._diag("adlx-init", "ADLX startup", "pass", f"ADLX initialized ({init_name}).")
        self._adlx_version = self._try_text(helper, "QueryVersion")

        system = self._invoke(helper, "GetSystemServices", "system services", stage="initialize")
        if system is None:
            raise ProviderUnavailable(
                "ADLX started, but GetSystemServices returned no system interface. "
                "Restart Windows or reinstall AMD Software: Adrenalin.",
                checks=self._checks,
                stage="initialize",
                call="GetSystemServices",
                hint="Close other GPU tools and restart Windows.",
            )
        self._system = system

        gpus = list(self._invoke(system, "GetGPUs", "GPU list", stage="initialize") or [])
        for index, gpu in enumerate(gpus):
            self._gpus_info.append(
                {
                    "name": self._try_text(gpu, "Name") or f"AMD GPU {index + 1}",
                    "type": self._try_text(gpu, "Type"),
                }
            )
        if not gpus:
            raise ProviderUnavailable(
                "ADLX found no AMD GPU. Check that your AMD Radeon GPU is enabled in Device "
                "Manager and that the display is connected to it.",
                checks=self._checks,
                stage="initialize",
                call="GetGPUs",
                hint="Update or reinstall AMD Software: Adrenalin, or move the display cable to your AMD Radeon GPU.",
            )
        names = [item["name"] for item in self._gpus_info]
        radeon = [gpu for gpu, name in zip(gpus, names) if "radeon" in name.lower()]
        pool = radeon or gpus
        discrete = [
            gpu
            for gpu, name in zip(gpus, names)
            if gpu in pool and "DISCRETE" in self._try_text(gpu, "Type").upper()
        ]
        self._gpu = (discrete or pool)[0]
        self._name = self._try_text(self._gpu, "Name").strip() or "AMD Radeon GPU"
        self._device_id = self._try_text(self._gpu, "DeviceId")
        vram, _ = self._try_value(self._gpu, "TotalVRAM", "total VRAM", cast=int)
        if vram and vram > 0:
            self._vram_mb = vram

        tuning, tuning_error = self._try_value(system, "GetGPUTuningServices", "GPU tuning service")
        self._tuning = tuning
        if tuning is None:
            self._service_issues["tuning"] = tuning_error or "ADLX returned no GPU tuning service."

        pms, pms_error = self._try_value(system, "GetPerformanceMonitoringServices", "performance monitoring service")
        self._pms = pms
        if pms is None:
            self._service_issues["pms"] = pms_error or "ADLX returned no performance monitoring service."

        self._resolve_interfaces()
        self._load_tuning_parameters()
        self._finish_capabilities()

        if not self._tolerant:
            missing = []
            if self._tuning is None:
                missing.append(self._service_issues.get("tuning") or "GPU tuning service is not available.")
            if self._pms is None:
                missing.append(self._service_issues.get("pms") or "Performance monitoring service is not available.")
            if self._tuning is not None and not callable(getattr(self._tuning, "ResetToFactory", None)):
                missing.append(
                    "ADLX call is missing: ResetToFactory is not available, so PulseTune cannot restore factory settings safely."
                )
            if missing:
                raise ProviderUnavailable(
                    "ADLX is missing required functions for live tuning: "
                    + " ".join(missing)
                    + " Run 'py app.py --smoke-test' for the full read-only report.",
                    checks=self._checks,
                    hint=MISSING_CALL_HINT,
                )

    def _resolve_interfaces(self):
        tuning = self._tuning
        gpu = self._gpu
        if tuning is None:
            return

        def supported(method, label):
            value, error = self._try_value(tuning, method, label, gpu)
            if error:
                return None, error
            return bool(value), None

        gfx_supported, gfx_error = supported("IsSupportedManualGFXTuning", "manual graphics tuning support")
        self._manual_support["gfx"] = gfx_supported
        if gfx_supported is True:
            self._gfx2, error = self._try_value(tuning, "GetManualGFXTuning2", "manual graphics tuning interface", gpu)
            if self._gfx2 is None:
                self._capability_issues["gfx2"] = error
            self._gfx1, _error = self._try_value(tuning, "GetManualGFXTuning1", "manual graphics tuning ranges", gpu)
        elif gfx_supported is False:
            self._capability_issues["gfx"] = "This GPU or driver reports that manual graphics tuning is not supported."
        else:
            self._capability_issues["gfx"] = gfx_error or "ADLX did not report manual graphics tuning support."

        power_supported, power_error = supported("IsSupportedManualPowerTuning", "manual power tuning support")
        self._manual_support["power"] = power_supported
        if power_supported is True:
            self._power, error = self._try_value(tuning, "GetManualPowerTuning", "manual power tuning interface", gpu)
            if self._power is None:
                self._capability_issues["power"] = error
        elif power_supported is False:
            self._capability_issues["power"] = "This GPU or driver reports that manual power tuning is not supported."
        else:
            self._capability_issues["power"] = power_error or "ADLX did not report manual power tuning support."

        fan_supported, fan_error = supported("IsSupportedManualFanTuning", "manual fan tuning support")
        self._manual_support["fan"] = fan_supported
        if fan_supported is True:
            self._fan, error = self._try_value(tuning, "GetManualFanTuning", "manual fan tuning interface", gpu)
            if self._fan is None:
                self._capability_issues["fan"] = error
        elif fan_supported is False:
            self._capability_issues["fan"] = "This GPU or driver reports that manual fan tuning is not supported."
        else:
            self._capability_issues["fan"] = fan_error or "ADLX did not report manual fan tuning support."

    def _load_tuning_parameters(self):
        gfx2 = self._gfx2
        gfx1 = self._gfx1
        power = self._power
        fan = self._fan

        # ---- core clock and voltage -------------------------------------
        voltage_range = None
        clock_range = None
        clock_issue = self._capability_issues.get("gfx")
        if gfx1 is not None:
            data, error = self._try_value(gfx1, "GetGPUTuningRanges", "GPU tuning ranges")
            if isinstance(data, dict):
                clock_range = _parse_range(data.get("frequency_range"), 25.0)
                voltage_range = _parse_range(data.get("voltage_range"), 5.0)
                if clock_range is None and error is None:
                    error = "GetGPUTuningRanges returned no usable frequency_range."
            if clock_range is None:
                clock_issue = clock_issue or error or "ADLX returned no core clock range."
        if clock_range is None and gfx2 is not None:
            data, error = self._try_value(gfx2, "GetGPUMaxFrequencyRange", "core clock range")
            clock_range = _parse_range(data, 25.0)
            if clock_range is None:
                clock_issue = clock_issue or error or "ADLX returned no usable core clock range."
        if voltage_range is None and gfx2 is not None:
            data, error = self._try_value(gfx2, "GetGPUVoltageRange", "GPU voltage range")
            voltage_range = _parse_range(data, 5.0)

        clock_default = None
        clock_default_issue = None
        if gfx2 is not None:
            for method in ("GetGPUMaxFrequencyDefault", "GetGPUMaxFrequency"):
                value, error = self._try_value(gfx2, method, "stock core clock")
                number = _number(value)
                if number is not None and number > 0:
                    clock_default = int(round(number))
                    break
                clock_default_issue = clock_default_issue or error or "ADLX returned no default core clock."
        if clock_range is not None:
            self._ranges["clock"] = clock_range
        if clock_default is not None:
            self._stock["clock_mhz"] = clock_default
        clock_setter_ok = callable(getattr(gfx2, "SetGPUMaxFrequency", None))
        clock_ok = gfx2 is not None and clock_range is not None and clock_default is not None and clock_setter_ok
        if not clock_ok:
            reasons = []
            if gfx2 is None:
                reasons.append(
                    self._capability_issues.get("gfx")
                    or self._capability_issues.get("gfx2")
                    or "ADLX did not return the manual graphics tuning interface (GetManualGFXTuning2)."
                )
            if clock_issue:
                reasons.append(clock_issue)
            if clock_default_issue:
                reasons.append(clock_default_issue)
            if gfx2 is not None and not clock_setter_ok:
                reasons.append("ADLX call is missing: SetGPUMaxFrequency is not available.")
            self._capability_issues["clock"] = " ".join(dict.fromkeys(r for r in reasons if r))
            clock_ok = False
        else:
            self._capability_issues.pop("clock", None)

        voltage_default = None
        voltage_default_issue = None
        if gfx2 is not None:
            for method in ("GetGPUVoltageDefault", "GetGPUVoltage"):
                value, error = self._try_value(gfx2, method, "stock GPU voltage")
                number = _number(value)
                if number is not None and number > 0:
                    voltage_default = int(round(number))
                    break
                voltage_default_issue = voltage_default_issue or error or "ADLX returned no default GPU voltage."
        if voltage_range is not None:
            self._ranges["voltage"] = voltage_range
        if voltage_default is not None:
            self._stock["voltage_mv"] = voltage_default
        voltage_setter_ok = callable(getattr(gfx2, "SetGPUVoltage", None))
        voltage_ok = gfx2 is not None and voltage_range is not None and voltage_default is not None and voltage_setter_ok
        if not voltage_ok:
            reasons = []
            if gfx2 is None:
                reasons.append(self._capability_issues.get("gfx") or "Manual graphics tuning interface is not available.")
            if voltage_range is None:
                reasons.append("ADLX returned no usable GPU voltage range.")
            if voltage_default is None:
                reasons.append(voltage_default_issue or "ADLX returned no default GPU voltage.")
            if gfx2 is not None and not voltage_setter_ok:
                reasons.append("ADLX call is missing: SetGPUVoltage is not available.")
            self._capability_issues["voltage"] = " ".join(dict.fromkeys(r for r in reasons if r))
        else:
            self._capability_issues.pop("voltage", None)

        # ---- power limit ------------------------------------------------
        power_ok = False
        if power is None:
            self._capability_issues.setdefault(
                "power",
                self._capability_issues.get("power") or self._service_issues.get("tuning") or "Manual power tuning interface is not available.",
            )
        else:
            data, error = self._try_value(power, "GetPowerLimitRange", "power limit range")
            power_range = _parse_range(data, 1.0)
            issue = None
            if error:
                issue = error
            elif power_range is None:
                issue = "ADLX returned no usable power limit range."
            elif power_range["min"] > 0 or power_range["max"] < 0 or power_range["min"] < -100 or power_range["max"] > 100:
                issue = (
                    "ADLX returned an unexpected power limit range "
                    f"({power_range['min']:g} to {power_range['max']:g}); PulseTune expects percentage values."
                )
            elif not callable(getattr(power, "SetPowerLimit", None)):
                issue = "ADLX call is missing: SetPowerLimit is not available."
            if issue:
                self._capability_issues["power"] = issue
            else:
                self._ranges["power"] = power_range
                self._capability_issues.pop("power", None)
                power_ok = True

        # ---- fan curve --------------------------------------------------
        fan_ok = False
        if fan is None:
            self._capability_issues.setdefault(
                "fan",
                self._capability_issues.get("fan") or self._service_issues.get("tuning") or "Manual fan tuning interface is not available.",
            )
        else:
            data, error = self._try_value(fan, "GetFanTuningRanges", "fan tuning ranges")
            speed_range = temp_range = None
            issue = error
            if isinstance(data, dict):
                speed_range = _parse_range(data.get("speed_range"), 1.0)
                temp_range = _parse_range(data.get("temperature_range"), 1.0)
            if speed_range is None or temp_range is None:
                issue = issue or "ADLX returned no usable fan speed or temperature range."
            states, state_error = self._try_value(fan, "GetFanTuningStates", "current fan curve")
            if issue is None:
                if not isinstance(states, list) or not states:
                    issue = state_error or "ADLX returned no fan curve points (GetFanTuningStates)."
                else:
                    for index, state in enumerate(states):
                        if not callable(getattr(state, "SetTemperature", None)) or not callable(getattr(state, "SetFanSpeed", None)):
                            issue = (
                                f"ADLX fan curve point {index + 1} is missing SetTemperature or SetFanSpeed."
                            )
                            break
                if issue is None and not callable(getattr(fan, "SetFanTuningStates", None)):
                    issue = "ADLX call is missing: SetFanTuningStates is not available."
            if issue:
                self._capability_issues["fan"] = issue
            else:
                self._ranges["fan"] = speed_range
                self._ranges["fan_temp"] = temp_range
                self._capability_issues.pop("fan", None)
                fan_ok = True

        self._capabilities.update(
            {
                "clock": bool(clock_ok),
                "voltage": bool(voltage_ok),
                "power": bool(power_ok),
                "fan": bool(fan_ok),
            }
        )
        self._stock_summary = {
            "max_clock_mhz": self._stock["clock_mhz"],
            "clock_offset_mhz": 0,
            "voltage_mv": self._stock["voltage_mv"],
            "voltage_offset_mv": 0,
            "power_limit_pct": 0,
            "fan_curve": None,
        }
        self._applied = copy.deepcopy(self._stock_summary)

    def _finish_capabilities(self):
        pms_ok = self._pms is not None
        self._capabilities.update(
            {
                "temperature": pms_ok,
                "hotspot": pms_ok if self._hotspot_seen is None else bool(self._hotspot_seen),
                "fps": pms_ok,
                "tuning": bool(
                    self._tuning is not None
                    and (self._capabilities["clock"] or self._capabilities["power"] or self._capabilities["fan"])
                ),
                "auto_tune": bool(pms_ok and self._capabilities["clock"] and self._capabilities["power"]),
            }
        )
        self._read_board_power()

    def _read_board_power(self):
        """Read the card's total board power once, for the info payload.

        The live sensor sample also reads GPUTotalBoardPower, but the card
        descriptor (and thus the power cap and display) is built from info()
        before the first sample, so capture it here. Falls back to None when
        the driver does not report it.
        """
        if self._pms is None:
            return
        try:
            metrics = self._invoke(
                self._pms, "GetCurrentGPUMetrics", "GPU sensor metrics", self._gpu, stage="sensor"
            )
        except Exception:
            return
        if metrics is None:
            return
        fn = getattr(metrics, "GPUTotalBoardPower", None)
        if not callable(fn):
            return
        try:
            raw = fn()
            value = float(raw)
        except (TypeError, ValueError, Exception):
            return
        if value and value > 0:
            self._board_power_w = value

    # ------------------------------------------------------------------ info
    def info(self):
        self._finish_capabilities()
        name = self._name
        vram_gb = int(round(self._vram_mb / 1024.0)) if self._vram_mb else 8
        board_power_w = self._board_power_w if self._board_power_w else 180.0
        # Resolve the card so the architecture and safe envelope reflect the
        # detected GPU. The manager uses this for the card descriptor.
        card = resolve_card(name, self._vram_mb, self._board_power_w)
        return {
            "name": name,
            "architecture": card.get("architecture") or "Unknown",
            "vram_gb": vram_gb,
            "vram_total_mb": int(self._vram_mb),
            "board_power_w": float(board_power_w),
            "backend": "AMD ADLX (official driver interface)",
            "is_simulation": False,
            "card_matched": bool(card.get("matched")),
            "card_profile": card.get("profile"),
            "device_id": self._device_id,
            "adlx_version": self._adlx_version,
            "package_version": self._package_version,
            "stock": copy.deepcopy(self._stock),
            "ranges": copy.deepcopy(self._ranges),
            "capabilities": copy.deepcopy(self._capabilities),
            "capability_issues": copy.deepcopy(self._capability_issues),
        }

    # -------------------------------------------------------------- applying
    def _rollback_after_failure(self):
        self._write_calls += 1
        try:
            result = self._invoke(self._tuning, "ResetToFactory", "factory reset rollback", self._gpu, stage="rollback")
            self._expect_ok(result, "factory reset rollback", method="ResetToFactory", stage="rollback", allowed=RESET_OK)
            self._applied = copy.deepcopy(self._stock_summary)
            self.tuning_blocked_reason = None
            return {"ok": True, "detail": "factory settings were restored"}
        except Exception as exc:
            detail = str(exc)
            self.tuning_blocked_reason = (
                "The last tuning change failed and the factory reset rollback also failed: "
                f"{detail} Reset tuning to defaults in AMD Software: Adrenalin and restart Windows."
            )
            return {"ok": False, "detail": detail}

    def _preflight(self, resolved):
        if self.tuning_blocked_reason:
            raise ProviderError(
                f"Tuning is blocked: {self.tuning_blocked_reason}",
                stage="apply",
                hint="Press Reset to stock in PulseTune, or reset tuning in AMD Software: Adrenalin and restart Windows.",
            )
        if self._tuning is None:
            raise ProviderError(
                "ADLX tuning service is not available, so no profile can be applied. No settings were changed. "
                "Run 'py app.py --smoke-test' for a read-only report.",
                stage="apply",
                call="GetGPUTuningServices",
                hint=MISSING_CALL_HINT,
            )
        self._require_callable(self._tuning, "ResetToFactory", "factory reset", stage="apply", no_change=True)

        if resolved["power_limit_pct"] != 0:
            if self._power is None or not self._capabilities.get("power"):
                raise ProviderError(
                    "Power limit tuning is not available: "
                    + (self._capability_issues.get("power") or "manual power tuning is not available.")
                    + " No settings were changed.",
                    stage="apply",
                    call="SetPowerLimit",
                    hint=MISSING_CALL_HINT,
                )
            self._require_callable(self._power, "SetPowerLimit", "power limit", stage="apply", no_change=True)

        if resolved["voltage_offset_mv"] != 0:
            if self._gfx2 is None or not self._capabilities.get("voltage"):
                raise ProviderError(
                    "Voltage tuning is not available: "
                    + (self._capability_issues.get("voltage") or "manual voltage tuning is not available.")
                    + " No settings were changed.",
                    stage="apply",
                    call="SetGPUVoltage",
                    hint=MISSING_CALL_HINT,
                )
            self._require_callable(self._gfx2, "SetGPUVoltage", "GPU voltage", stage="apply", no_change=True)

        if resolved["clock_offset_mhz"] != 0:
            if self._gfx2 is None or not self._capabilities.get("clock"):
                raise ProviderError(
                    "Core clock tuning is not available: "
                    + (self._capability_issues.get("clock") or "manual core clock tuning is not available.")
                    + " No settings were changed.",
                    stage="apply",
                    call="SetGPUMaxFrequency",
                    hint=MISSING_CALL_HINT,
                )
            self._require_callable(self._gfx2, "SetGPUMaxFrequency", "maximum core clock", stage="apply", no_change=True)

    def _apply_fan(self, curve, safety):
        if self._fan is None:
            raise ProviderError(
                "Manual fan tuning is not supported on this GPU. Stock fan control remains.",
                stage="apply_fan",
                call="GetManualFanTuning",
                hint="The fan curve was skipped. Power and clock changes are not affected.",
            )
        ranges = self._invoke(self._fan, "GetFanTuningRanges", "fan tuning ranges", stage="apply_fan")
        if not isinstance(ranges, dict):
            raise ProviderError(
                "ADLX returned no fan tuning ranges (GetFanTuningRanges). Stock fan control remains.",
                stage="apply_fan",
                call="GetFanTuningRanges",
                hint="The fan curve was skipped.",
            )
        temp_range = _parse_range(ranges.get("temperature_range"), 1.0)
        speed_range = _parse_range(ranges.get("speed_range"), 1.0)
        if temp_range is None or speed_range is None:
            raise ProviderError(
                "ADLX returned unusable fan tuning ranges. Stock fan control remains.",
                stage="apply_fan",
                call="GetFanTuningRanges",
                hint="The fan curve was skipped.",
            )
        points = sanitize_fan_curve(curve, safety, temp_range, speed_range)
        states = self._invoke(self._fan, "GetFanTuningStates", "current fan curve", stage="apply_fan")
        if not states:
            raise ProviderError(
                "ADLX returned no fan curve points (GetFanTuningStates). Stock fan control remains.",
                stage="apply_fan",
                call="GetFanTuningStates",
                hint="The fan curve was skipped.",
            )
        states = list(states)
        count = len(states)
        if count == 1:
            target_points = [[int(round(points[-1][0])), int(round(points[-1][1]))]]
        elif count != len(points):
            t_first, t_last = float(points[0][0]), float(points[-1][0])
            target_points = []
            for index in range(count):
                temp = t_first + (t_last - t_first) * index / float(count - 1)
                target_points.append([int(round(temp)), int(round(interp_curve(points, temp)))] )
        else:
            target_points = points
        for state, point in zip(states, target_points):
            self._invoke(state, "SetTemperature", "fan curve temperature", int(point[0]), stage="apply_fan")
            self._invoke(state, "SetFanSpeed", "fan curve speed", int(point[1]), stage="apply_fan")
        result = self._invoke(self._fan, "SetFanTuningStates", "manual fan curve", states, stage="apply_fan")
        self._expect_ok(result, "manual fan curve", method="SetFanTuningStates", stage="apply_fan")

    def apply(self, profile, safety):
        resolved = resolve_settings(profile, safety, self._stock, self._ranges)
        self._preflight(resolved)
        warnings = []
        if resolved["fan_curve"] and not self._capabilities.get("fan"):
            warnings.append(
                "Fan curve was not applied: "
                + (self._capability_issues.get("fan") or "manual fan tuning is not available.")
                + " Stock fan control remains."
            )
        self._write_calls += 1
        try:
            result = self._invoke(self._tuning, "ResetToFactory", "factory reset", self._gpu, stage="apply")
            self._expect_ok(result, "factory reset", method="ResetToFactory", stage="apply", allowed=RESET_OK)
            if resolved["fan_curve"] and self._capabilities.get("fan"):
                try:
                    self._apply_fan(resolved["fan_curve"], safety)
                except Exception as exc:
                    warnings.append(f"Fan curve was not applied: {exc} Stock fan control remains.")
            if resolved["power_limit_pct"] != 0:
                result = self._invoke(self._power, "SetPowerLimit", "power limit", int(resolved["power_limit_pct"]), stage="apply")
                self._expect_ok(result, "power limit", method="SetPowerLimit", stage="apply")
            if resolved["voltage_mv"] != self._stock["voltage_mv"]:
                result = self._invoke(self._gfx2, "SetGPUVoltage", "GPU voltage", int(resolved["voltage_mv"]), stage="apply")
                self._expect_ok(result, "GPU voltage", method="SetGPUVoltage", stage="apply")
            if resolved["max_clock_mhz"] != self._stock["clock_mhz"]:
                result = self._invoke(self._gfx2, "SetGPUMaxFrequency", "maximum core clock", int(resolved["max_clock_mhz"]), stage="apply")
                self._expect_ok(result, "maximum core clock", method="SetGPUMaxFrequency", stage="apply")
        except Exception as exc:
            rollback = self._rollback_after_failure()
            base = str(exc)
            if rollback["ok"]:
                message = f"{base} Rollback: factory settings were restored."
                hint = getattr(exc, "hint", None) or APPLY_CALL_HINT
            else:
                message = (
                    f"{base} Rollback FAILED: {rollback['detail']}. "
                    "Reset tuning to defaults in AMD Software: Adrenalin and restart Windows."
                )
                hint = (
                    "The driver rejected a tuning call and the factory reset rollback also failed. "
                    "Reset tuning in AMD Software: Adrenalin and restart Windows before trying again."
                )
            raise ProviderError(
                message,
                stage="apply",
                call=getattr(exc, "call", None),
                result=getattr(exc, "result", None),
                hint=hint,
            ) from exc
        self._applied = copy.deepcopy(resolved)
        self.tuning_blocked_reason = None
        return {"applied": copy.deepcopy(resolved), "warnings": warnings}

    def reset(self):
        if self._tuning is None:
            raise ProviderError(
                "ADLX tuning service is not available, so factory settings cannot be restored through PulseTune. "
                "Reset tuning in AMD Software: Adrenalin. No settings were changed.",
                stage="reset",
                call="GetGPUTuningServices",
                hint=MISSING_CALL_HINT,
            )
        self._write_calls += 1
        result = self._invoke(self._tuning, "ResetToFactory", "factory reset", self._gpu, stage="reset")
        self._expect_ok(result, "factory reset", method="ResetToFactory", stage="reset", allowed=RESET_OK)
        self._applied = copy.deepcopy(self._stock_summary)
        self.tuning_blocked_reason = None
        return {"applied": copy.deepcopy(self._stock_summary), "warnings": []}

    # --------------------------------------------------------------- sensors
    def sample(self, workload=None):
        if self._pms is None:
            raise ProviderError(
                "ADLX performance monitoring service is not available, so GPU sensors cannot be read. "
                + (self._service_issues.get("pms") or ""),
                stage="sensor",
                call="GetPerformanceMonitoringServices",
                hint=SENSOR_HINT,
            )
        metrics = self._invoke(self._pms, "GetCurrentGPUMetrics", "GPU sensor metrics", self._gpu, stage="sensor")
        if metrics is None:
            raise ProviderError(
                "ADLX returned no GPU metrics (GetCurrentGPUMetrics). The thermal guard and tuner need a valid temperature reading.",
                stage="sensor",
                call="GetCurrentGPUMetrics",
                hint=SENSOR_HINT,
            )

        issues = {}

        def read(name, cast=float):
            fn = getattr(metrics, name, None)
            if not callable(fn):
                issues[name] = f"method {name} is missing in this driver"
                return None
            try:
                raw = fn()
            except Exception as exc:
                issues[name] = f"{name} raised {type(exc).__name__}: {exc}"
                return None
            if raw is None:
                issues[name] = f"{name} returned no value"
                return None
            try:
                return cast(raw)
            except (TypeError, ValueError):
                issues[name] = f"{name} returned an invalid value: {raw!r}"
                return None

        edge = read("GPUTemperature")
        if edge is None or edge <= 0:
            reason = issues.get("GPUTemperature") or f"GPUTemperature returned {edge!r}"
            self._last_sensor_issues = issues
            raise ProviderError(
                f"GPU temperature reading is missing ({reason}). The thermal guard and tuner need a valid edge temperature; no tuning change was made by this read.",
                stage="sensor",
                call="GPUTemperature",
                result="NO_TEMPERATURE",
                hint=SENSOR_HINT,
            )

        hotspot = read("GPUHotspotTemperature")
        if hotspot is not None and hotspot <= 0:
            issues["GPUHotspotTemperature"] = "returned a non-positive value"
            hotspot = None
        self._hotspot_seen = hotspot is not None
        self._capabilities["hotspot"] = bool(self._hotspot_seen)

        fan_duty = read("GPUFanDuty")
        fan_rpm = read("GPUFanSpeed", int)
        power = read("GPUPower")
        board_power = read("GPUTotalBoardPower")
        total_power = board_power if board_power is not None else power
        vram_used = read("GPUVRAM", int)
        vram_clock = read("GPUVRAMClockSpeed", int)
        clock = read("GPUClockSpeed", int)
        voltage = read("GPUVoltage", int)
        usage = read("GPUUsage")

        fps = None
        fps_fn = getattr(self._pms, "GetCurrentFPS", None)
        if callable(fps_fn):
            try:
                fps_metrics = fps_fn()
                fps_fn2 = getattr(fps_metrics, "FPS", None) if fps_metrics is not None else None
                raw_fps = fps_fn2() if callable(fps_fn2) else None
                if raw_fps is not None and int(raw_fps) > 0:
                    fps = int(raw_fps)
            except Exception as exc:
                issues["FPS"] = f"GetCurrentFPS failed: {type(exc).__name__}: {exc}"
        else:
            issues["FPS"] = "GetCurrentFPS is missing in this driver"

        self._last_sensor_issues = issues
        return {
            "ts": time.time(),
            "edge_c": round(edge, 1),
            "hotspot_c": round(hotspot, 1) if hotspot is not None else None,
            "fan_pct": round(fan_duty, 1) if fan_duty is not None else None,
            "fan_rpm": int(fan_rpm) if fan_rpm is not None else None,
            "power_w": round(total_power, 1) if total_power is not None else None,
            "clock_mhz": int(clock) if clock is not None else None,
            "voltage_mv": int(voltage) if voltage is not None else None,
            "usage_pct": round(usage, 1) if usage is not None else None,
            "vram_used_mb": int(vram_used) if vram_used is not None else None,
            "vram_total_mb": int(self._vram_mb),
            "vram_clock_mhz": int(vram_clock) if vram_clock is not None else None,
            "fps": fps,
        }

    # ------------------------------------------------------------ smoke test
    def run_smoke_test(self, sample_count=3, interval=0.35):
        """Read-only hardware check. Never calls a tuning or fan setter."""
        started = time.time()
        samples = []
        checks = []
        try:
            self._smoke_body(checks, samples, sample_count, interval)
        except Exception as exc:
            checks.append(
                {
                    "id": "smoke-error",
                    "label": "Smoke test",
                    "status": "fail",
                    "detail": f"The read-only smoke test stopped early: {type(exc).__name__}: {exc}",
                    "hint": "Restart PulseTune and run the smoke test again. No tuning settings were changed by this test.",
                }
            )
        return build_smoke_report(
            started,
            checks,
            gpu=self._name,
            adlx_version=self._adlx_version,
            package_version=self._package_version,
            samples=samples,
        )

    def _smoke_body(self, checks, samples, sample_count, interval):
        def add(check_id, label, status, detail, hint=None):
            checks.append(
                {
                    "id": check_id,
                    "label": label,
                    "status": status,
                    "detail": str(detail),
                    "hint": hint,
                }
            )

        writes_before = self._write_calls
        add(
            "adlx-startup",
            "ADLX startup",
            "pass",
            f"AMD ADLX {self._adlx_version or 'version not reported'}; "
            f"amd-adlx package {self._package_version or 'version not reported'}.",
        )

        card = resolve_card(self._name, self._vram_mb, self._board_power_w)
        if card.get("matched"):
            add(
                "gpu",
                "Graphics processor",
                "pass",
                f"{self._name} (device ID {self._device_id or 'not reported'}, "
                f"{self._vram_mb} MB VRAM, {card.get('board_power_w', 0):g} W board power, "
                f"{card.get('architecture')}).",
                f"PulseTune has a tuned safety envelope for the {card.get('profile')}.",
            )
        else:
            add(
                "gpu",
                "Graphics processor",
                "warn",
                f"{self._name} (device ID {self._device_id or 'not reported'}, "
                f"{self._vram_mb} MB VRAM). {len(self._gpus_info)} AMD GPU(s) reported.",
                "PulseTune does not have a specific profile for this GPU. A conservative "
                "generic safety envelope will be used. Check the limits before tuning.",
            )

        if self._tuning is not None:
            add("tuning-service", "GPU tuning service", "pass", "ADLX GPU tuning service is available.")
        else:
            add(
                "tuning-service",
                "GPU tuning service",
                "fail",
                self._service_issues.get("tuning") or "ADLX returned no GPU tuning service.",
                "Update AMD Software: Adrenalin so the driver exposes GPU tuning, then retry.",
            )
        if self._pms is not None:
            add("monitoring-service", "Sensor monitoring service", "pass", "ADLX performance monitoring service is available.")
        else:
            add(
                "monitoring-service",
                "Sensor monitoring service",
                "fail",
                self._service_issues.get("pms") or "ADLX returned no performance monitoring service.",
                "Update AMD Software: Adrenalin so the driver exposes GPU sensors, then retry.",
            )

        if self._capabilities.get("clock"):
            add(
                "clock-tuning",
                "Core clock tuning",
                "pass",
                f"Stock {self._stock['clock_mhz']} MHz, range {_range_text(self._ranges['clock'])}. "
                "SetGPUMaxFrequency is available.",
            )
        else:
            add(
                "clock-tuning",
                "Core clock tuning",
                "fail",
                self._capability_issues.get("clock") or "Manual core clock tuning is not available.",
                "Auto-tune needs core clock control. Update AMD Software: Adrenalin and retry.",
            )

        if self._capabilities.get("power"):
            add(
                "power-tuning",
                "Power limit tuning",
                "pass",
                f"Range {_range_text(self._ranges['power'])} percent. SetPowerLimit is available.",
            )
        else:
            add(
                "power-tuning",
                "Power limit tuning",
                "fail",
                self._capability_issues.get("power") or "Manual power limit tuning is not available.",
                "Auto-tune needs power limit control. Update AMD Software: Adrenalin and retry.",
            )

        if self._capabilities.get("voltage"):
            add(
                "voltage-tuning",
                "Voltage tuning (optional)",
                "pass",
                f"Stock {self._stock['voltage_mv']} mV, range {_range_text(self._ranges['voltage'])} mV. "
                "SetGPUVoltage is available.",
            )
        else:
            add(
                "voltage-tuning",
                "Voltage tuning (optional)",
                "warn",
                self._capability_issues.get("voltage") or "Manual voltage tuning is not available.",
                "Auto-tune never changes voltage. Undervolt profiles will be rejected cleanly instead of half-applied.",
            )

        if self._capabilities.get("fan"):
            add(
                "fan-tuning",
                "Fan curve tuning (optional)",
                "pass",
                f"Manual fan curve is writable (speed {_range_text(self._ranges['fan'])} percent, "
                f"temperature {_range_text(self._ranges['fan_temp'])} C).",
            )
        else:
            add(
                "fan-tuning",
                "Fan curve tuning (optional)",
                "warn",
                self._capability_issues.get("fan") or "Manual fan curve tuning is not available.",
                "Profiles will use the driver fan curve. Stock cooling may limit auto-tune results.",
            )

        if self._tuning is not None:
            at_factory, error = self._try_value(self._tuning, "IsAtFactory", "factory state", self._gpu)
            if error:
                add("factory-state", "Factory setting state", "info", f"Could not read IsAtFactory: {error}")
            elif at_factory is True:
                add("factory-state", "Factory setting state", "pass", "ADLX reports that the GPU is at factory settings.")
            elif at_factory is False:
                add(
                    "factory-state",
                    "Factory setting state",
                    "warn",
                    "ADLX reports that custom GPU settings are active (for example from AMD Software or another tool). "
                    "This read-only test did not change them.",
                    "Press Reset to stock in PulseTune before tuning, or confirm that the current settings are intended.",
                )
            else:
                add("factory-state", "Factory setting state", "info", "ADLX did not report a factory state.")

        count = max(1, int(sample_count))
        sample_errors = []
        for index in range(count):
            try:
                samples.append(self.sample())
            except Exception as exc:
                sample_errors.append(str(exc))
                break
            if index < count - 1 and interval > 0:
                time.sleep(float(interval))

        if not samples:
            detail = sample_errors[0] if sample_errors else "ADLX returned no sensor samples."
            add(
                "temperature",
                "Edge temperature sensor",
                "fail",
                detail,
                SENSOR_HINT,
            )
        else:
            def values(key):
                return [s[key] for s in samples if s.get(key) is not None]

            edges = values("edge_c")
            add(
                "temperature",
                "Edge temperature sensor",
                "pass",
                f"{len(edges)} valid reading(s): {min(edges):g} to {max(edges):g} C "
                f"(latest {samples[-1]['edge_c']:g} C).",
            )

            hotspots = values("hotspot_c")
            if hotspots:
                add(
                    "hotspot",
                    "Hotspot temperature sensor",
                    "pass",
                    f"{len(hotspots)} valid reading(s): {min(hotspots):g} to {max(hotspots):g} C "
                    f"(latest {samples[-1]['hotspot_c']:g} C).",
                )
            else:
                add(
                    "hotspot",
                    "Hotspot temperature sensor",
                    "warn",
                    "Hotspot temperature is not reported. "
                    + (self._last_sensor_issues.get("GPUHotspotTemperature") or "ADLX returned no value."),
                    "The tuner and guard will use edge temperature only. This works, but the target is less precise.",
                )

            def sensor_check(check_id, label, key, unit, hint=None):
                vals = values(key)
                if vals:
                    add(check_id, label, "pass", f"Latest {vals[-1]:g} {unit} across {len(vals)} sample(s).")
                else:
                    detail = self._last_sensor_issues.get(
                        {
                            "clock_mhz": "GPUClockSpeed",
                            "power_w": "GPUTotalBoardPower",
                        }.get(key, key),
                        "ADLX did not return a value.",
                    )
                    add(check_id, label, "warn", detail, hint)

            sensor_check(
                "clock-sensor",
                "Core clock sensor",
                "clock_mhz",
                "MHz",
                "Tuning can continue without clock feedback, but clock displays and trial logs will be blank.",
            )
            sensor_check(
                "power-sensor",
                "Board power sensor",
                "power_w",
                "W",
                "Tuning can continue without power feedback, but power displays and trial logs will be blank.",
            )
            fan_duty_values = values("fan_pct")
            fan_rpm_values = values("fan_rpm")
            if fan_duty_values or fan_rpm_values:
                parts = []
                if fan_duty_values:
                    parts.append(f"duty {fan_duty_values[-1]:g}%")
                if fan_rpm_values:
                    parts.append(f"speed {fan_rpm_values[-1]:g} RPM")
                add("fan-sensor", "Fan speed sensor", "pass", "Latest " + ", ".join(parts) + ".")
            else:
                add(
                    "fan-sensor",
                    "Fan speed sensor",
                    "warn",
                    "ADLX did not return fan duty or fan RPM.",
                    "Fan tuning and thermal protection can still use temperature, but the fan display will be blank.",
                )
            fps_values = values("fps")
            if fps_values:
                add("fps-sensor", "FPS sensor", "pass", f"Latest FPS {fps_values[-1]:g}.")
            else:
                add(
                    "fps-sensor",
                    "FPS sensor",
                    "info",
                    "No FPS above zero was reported. This is normal on the desktop or at idle; "
                    "FPS is only read while a game or benchmark runs.",
                )

        if self._write_calls == writes_before:
            add(
                "read-only",
                "Read-only guarantee",
                "pass",
                "No factory reset, tuning setter, or fan setter was called during this test.",
            )
        else:
            add(
                "read-only",
                "Read-only guarantee",
                "fail",
                "An internal error caused a write call during the smoke test. Do not tune until this is investigated.",
            )

    # ----------------------------------------------------------------- close
    def close(self):
        if self._closed:
            return
        self._closed = True
        helper = getattr(self, "_helper", None)
        if helper is not None:
            try:
                fn = getattr(helper, "Terminate", None)
                if callable(fn):
                    fn()
            except Exception:
                pass


# ---------------------------------------------------------------- reports
def build_smoke_report(
    started,
    checks,
    *,
    gpu="",
    adlx_version="",
    package_version="",
    samples=None,
    mode="live",
    summary=None,
):
    statuses = [check.get("status") for check in checks]
    if "fail" in statuses:
        status = "fail"
    elif "warn" in statuses:
        status = "warn"
    else:
        status = "pass"
    if summary is None:
        if status == "pass":
            summary = "All live ADLX checks passed. This was a read-only test: no tuning settings were changed."
        elif status == "warn":
            summary = "Live ADLX works with warnings. This was a read-only test: no tuning settings were changed."
        else:
            summary = "The live ADLX check failed. No tuning was applied by this test. Fix the failed items and run it again."
    return {
        "id": "smoke-" + uuid.uuid4().hex[:8],
        "ts": time.time(),
        "mode": mode,
        "read_only": True,
        "status": status,
        "summary": summary,
        "gpu": gpu,
        "adlx_version": adlx_version,
        "package_version": package_version,
        "checks": checks,
        "sample_count": len(samples or []),
        "duration_s": round(time.time() - started, 1),
    }


def run_hardware_smoke_test(adlx_module=None, sample_count=3, interval=0.35):
    """Create a tolerant provider, run the read-only check, and close ADLX."""
    started = time.time()
    try:
        provider = AdlxProvider(adlx_module=adlx_module, tolerant=True)
    except Exception as exc:
        checks = []
        if isinstance(exc, ProviderError):
            checks = list(exc.checks or [])
            hint = exc.hint
        else:
            hint = GENERIC_RESULT_HINT
        if not any(check.get("status") == "fail" for check in checks):
            checks.append(
                {
                    "id": "adlx-required",
                    "label": "ADLX setup",
                    "status": "fail",
                    "detail": str(exc),
                    "hint": hint,
                }
            )
        return build_smoke_report(started, checks, summary=None)
    try:
        return provider.run_smoke_test(sample_count=sample_count, interval=interval)
    finally:
        provider.close()


def simulation_smoke_report(info=None):
    """Read-only report used when no hardware backend is active."""
    started = time.time()
    gpu = (info or {}).get("name", "AMD Radeon GPU (simulation model)")
    checks = [
        {
            "id": "simulation",
            "label": "Hardware backend",
            "status": "warn",
            "detail": "Simulation mode is active. This test uses the built-in model and does not read or change the AMD GPU.",
            "hint": "On Windows with AMD Software: Adrenalin and amd-adlx installed, run this test again or use: py app.py --smoke-test",
        },
        {
            "id": "read-only",
            "label": "Read-only guarantee",
            "status": "pass",
            "detail": "No hardware settings were read or changed by this simulated smoke test.",
        },
    ]
    return build_smoke_report(
        started,
        checks,
        gpu=gpu,
        mode="simulation",
        samples=[],
        summary="Simulation backend: no hardware was read or changed. Run this check on Windows before tuning the real card.",
    )
