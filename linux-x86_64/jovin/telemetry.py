"""Linux power observations. NVML reports board power in milliwatts."""
import ctypes
from pathlib import Path
import time

RAPL = Path("/sys/class/powercap/intel-rapl:0")
AC = Path("/sys/class/power_supply/ACAD/online")


def number(path):
    try:
        return int(path.read_text().strip())
    except (OSError, ValueError):
        return None


class Monitor:
    def __init__(self):
        self.device = ctypes.c_void_p()
        try:
            self.lib = ctypes.CDLL("libnvidia-ml.so.1")
            self.ready = self.lib.nvmlInit_v2() == 0
            if self.ready:
                rc = self.lib.nvmlDeviceGetHandleByPciBusId_v2(b"0000:01:00.0", ctypes.byref(self.device))
                if rc:
                    self.close()
        except (OSError, AttributeError):
            self.ready = False

    def close(self):
        if self.ready:
            self.lib.nvmlShutdown()
            self.ready = False

    def power(self):
        if self.ready:
            value = ctypes.c_uint()
            if self.lib.nvmlDeviceGetPowerUsage(self.device, ctypes.byref(value)) == 0:
                return value.value
        return None

    def sample(self):
        return {"time_ns":time.monotonic_ns(), "ac":number(AC), "gpu_mw":self.power(),
                "package_uj":number(RAPL/"energy_uj"),
                "cpu_khz":number(Path("/sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq"))}


def gpu_joules(samples):
    values = [s["gpu_mw"] for s in samples]
    if any(w is None for w in values):
        return None, "GPU power sensor unavailable"
    elapsed = samples[-1]["time_ns"] - samples[0]["time_ns"]
    if elapsed < 1_000_000_000:
        return None, "trial shorter than one second of power observations"
    if len(set(values)) < 2:
        return None, "constant power samples; sensor freshness unconfirmed"
    joules = sum((b["time_ns"]-a["time_ns"])*(a["gpu_mw"]+b["gpu_mw"])/2e12
                 for a,b in zip(samples,samples[1:]))
    return joules, "trapezoidal estimate from NVML board power"
