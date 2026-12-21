"""ROG Ally Decky plugin: TDP, platform profile, CPU (boost/SMT/EPP), GPU clocks, RGB, battery limit.

Runs as root (plugin.json flag) and writes the kernel's sysfs knobs directly.
Settings left at None are never touched, so Steam/asusd keep control of them.
"""
import asyncio
import colorsys
import glob
import json
import math
import os
import shutil
import signal
import subprocess
import sys
import time

import decky

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import optiscaler  # noqa: E402
import protondb  # noqa: E402
import updater  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
try:
    with open(os.path.join(HERE, "plugin.json")) as _f:
        VERSION = json.load(_f)["version"]
except (OSError, ValueError, KeyError):
    VERSION = "0"

ROOT = os.environ.get("ROGALLY_SYSROOT", "")  # test hook: prefix for every sysfs path
ARM = "/sys/class/firmware-attributes/asus-armoury/attributes"
CPU = "/sys/devices/system/cpu"
LED = "/sys/class/leds/ally:rgb:joystick_rings"
PROFILE = "/sys/firmware/acpi/platform_profile"
BAT = "/sys/class/power_supply/BAT0/charge_control_end_threshold"
RUMBLE = "/sys/bus/hid/devices/*/vibration_intensity"  # hid-asus-ally: "left right", 0-100
BATDIR = "/sys/class/power_supply/BAT0"
SOM = ["com.steampowered.SteamOSManager1", "/com/steampowered/SteamOSManager1",
       "com.steampowered.SteamOSManager1.BatteryChargeLimit1", "MaxChargeLevel"]


def rumble_path():
    hits = glob.glob(p(RUMBLE))
    return hits[0][len(ROOT):] if hits else None


def rumble_level():
    path = rumble_path()
    v = (rd(path, "") or "").split() if path else []
    return int(v[0]) if v and v[0].isdigit() else 100

PROFILES = ["quiet", "balanced", "performance"]
EPPS = ["performance", "balance_performance", "balance_power", "power"]
DEFAULTS = {
    "profile": None, "tdp_enabled": None, "tdp": None, "epp": None, "boost": None, "smt": None,
    "gpu_manual": None, "gpu_min": None, "gpu_max": None,
    "led_on": None, "led_hue": None, "led_brightness": None, "led_effect": None, "led_speed": None, "ambi_stick": None,
    "battery_limit": None, "rumble": None,
}
EFFECTS = ["static", "breathe", "pulse", "rainbow", "wave", "flash", "ambilight", "battery"]
PERIODS = {1: 6.0, 2: 3.0, 3: 1.5}  # led_speed -> seconds per cycle
FPS = 15


def hue_rgb(hue, level=1.0):
    r, g, b = (round(c * 255 * level) for c in colorsys.hsv_to_rgb((hue % 360) / 360, 1, 1))
    return (r << 16) | (g << 8) | b


def led_frame(effect, hue, t, period, zones):
    """Colour of each zone (0xRRGGBB) at time t for a software effect."""
    phase = (t % period) / period
    if effect == "breathe":
        return [hue_rgb(hue, (1 - math.cos(2 * math.pi * phase)) / 2)] * zones
    if effect == "pulse":  # quick rise, slow fade
        return [hue_rgb(hue, max(0.0, 1 - phase / 0.6))] * zones
    if effect == "flash":
        return [hue_rgb(hue, 1.0 if phase < 0.5 else 0.0)] * zones
    if effect == "rainbow":
        return [hue_rgb(phase * 360)] * zones
    if effect == "wave":  # each zone a quarter turn behind the previous one
        return [hue_rgb(phase * 360 + z * 360 / zones) for z in range(zones)]
    return [hue_rgb(hue)] * zones

AMBI_W, AMBI_H = 32, 18
AMBI_SMOOTH = {1: 0.15, 2: 0.35, 3: 0.7}  # led_speed -> share of the new frame (higher reacts faster)
# zone order measured on the Ally X: left stick bottom, left top, right bottom, right top
# shortcut: videorate can't cap gamescope's untimestamped stream, so frames are dropped in Python (~5 % of a core)
AMBI_CMD = ["gst-launch-1.0", "-q", "pipewiresrc", "target-object=gamescope", "!", "videoscale", "!", f"video/x-raw,width={AMBI_W},height={AMBI_H}", "!", "videoconvert",
            "!", "video/x-raw,format=RGB", "!", "fdsink", "fd=1"]


def ambi_areas(w, h, stick=False):
    """(columns, rows) sampled for the left then right ring."""
    if not stick:  # outer quarter of each side, full height
        q = max(1, w // 4)
        return [(range(0, q), range(0, h)), (range(w - q, w), range(0, h))]
    # a ring-sized square (a third of the screen height) beside each stick: left one high, right one low
    s = max(2, h // 3)
    top_l, top_r = h // 6, h // 2
    return [(range(0, s), range(top_l, top_l + s)), (range(w - s, w), range(top_r, top_r + s))]


def ambi_colors(frame, w=AMBI_W, h=AMBI_H, stick=False):
    """[(r, g, b)] for the 4 zones from an RGB frame: each side's area split into bottom then top half."""
    out = []
    for xs, rows in ambi_areas(w, h, stick):
        mid = rows.start + len(rows) // 2
        for ys in (range(mid, rows.stop), range(rows.start, mid)):  # bottom then top
            px = [frame[(y * w + x) * 3:(y * w + x) * 3 + 3] for y in ys for x in xs]
            r, g, b = (sum(c[i] for c in px) / len(px) / 255 for i in range(3))
            hh, ss, vv = colorsys.rgb_to_hsv(r, g, b)
            # screen averages look grey and dim on LEDs: push saturation and brightness up
            out.append(tuple(c * 255 for c in colorsys.hsv_to_rgb(hh, min(1.0, ss * 1.5), min(1.0, vv * 1.6))))
    return out


# order matters: the profile resets PPT, a PPT write flips the profile to "custom" and asusd then rewrites EPP
APPLY_ORDER = ["profile", "tdp_enabled", "epp", "boost", "smt", "gpu_manual", "led_on", "battery_limit", "rumble"]


def p(path):
    return ROOT + path


def rd(path, default=None):
    try:
        with open(p(path)) as f:
            return f.read().strip()
    except OSError:
        return default


def wr(path, value):
    try:
        with open(p(path), "w") as f:
            f.write(str(value))
        return True
    except OSError as e:
        decky.logger.error(f"write {path}={value}: {e}")
        return False


def run(cmd):
    exe = shutil.which(cmd[0]) or cmd[0]
    try:
        subprocess.run([exe, *cmd[1:]], timeout=10, capture_output=True)
    except (OSError, subprocess.SubprocessError) as e:
        decky.logger.error(f"{cmd}: {e}")


def gpu_dir():
    hits = glob.glob(p("/sys/class/drm/card*/device/pp_od_clk_voltage"))
    return os.path.dirname(hits[0])[len(ROOT):] if hits else None


def gpu_clocks():
    """(cur_min, cur_max, range_min, range_max) from pp_od_clk_voltage."""
    d = gpu_dir()
    txt = rd(f"{d}/pp_od_clk_voltage", "") if d else ""
    cur, rng, section = {}, (800, 2700), None
    for line in txt.splitlines():
        line = line.strip()
        if line.endswith(":") and not line[0].isdigit():
            section = line[:-1]
        elif section == "OD_SCLK" and ":" in line:
            i, v = line.split(":", 1)
            cur[int(i)] = int(v.strip().lower().removesuffix("mhz"))
        elif section == "OD_RANGE" and line.startswith("SCLK:"):
            lo, hi = line[5:].split()
            rng = (int(lo.lower().removesuffix("mhz")), int(hi.lower().removesuffix("mhz")))
    return cur.get(0, rng[0]), cur.get(1, rng[1]), rng[0], rng[1]


def arm(name, field="current_value", default=0):
    v = rd(f"{ARM}/{name}/{field}")
    return int(v) if v and v.lstrip("-").isdigit() else default


def clamp(v, lo, hi):
    return max(lo, min(hi, int(v)))


def as_user(*cmd):
    """cmd run as the desktop user, on its session bus (Steam's services live there)."""
    import pwd
    u = pwd.getpwuid(1000)
    return ["runuser", "-u", u.pw_name, "--", "env", f"XDG_RUNTIME_DIR=/run/user/{u.pw_uid}",
            f"DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/{u.pw_uid}/bus", *cmd]


def num(path, div=1, nd=1):
    v = rd(path)
    try:
        return round(int(v) / div, nd)
    except (TypeError, ValueError):
        return None


def hwmon(name):
    for d in sorted(glob.glob(p("/sys/class/hwmon/hwmon*"))):
        if rd(d[len(ROOT):] + "/name") == name:
            return d[len(ROOT):]
    return None


def backlight():
    hits = sorted(glob.glob(p("/sys/class/backlight/*/brightness")))
    return hits[0][len(ROOT):] if hits else None


def read_status():
    """Live sensors and battery details for the Infos tab (None where a file is missing)."""
    k, g, f = hwmon("k10temp"), hwmon("amdgpu"), hwmon("asus")
    full, design = num(f"{BATDIR}/energy_full", 1e6), num(f"{BATDIR}/energy_full_design", 1e6)
    now, watts = num(f"{BATDIR}/energy_now", 1e6), num(f"{BATDIR}/power_now", 1e6)
    status = rd(f"{BATDIR}/status", "") or ""
    return {
        "cpu_temp": num(f"{k}/temp1_input", 1000, 0) if k else None,
        "gpu_temp": num(f"{g}/temp1_input", 1000, 0) if g else None,
        "gpu_mhz": num(f"{g}/freq1_input", 1e6, 0) if g else None,
        "fan_rpm": num(f"{f}/fan1_input", 1, 0) if f else None,
        "watts": watts, "status": status, "capacity": num(f"{BATDIR}/capacity", 1, 0),
        "energy_full": full, "energy_design": design, "cycles": num(f"{BATDIR}/cycle_count", 1, 0),
        "health": round(full * 100 / design) if full and design else None,
        "hours_left": round(now / watts, 1) if status == "Discharging" and now and watts else None,
        "charge_limit": num(BAT, 1, 0),
    }


def device_info():
    cpu = next((ln.split(":", 1)[1].strip() for ln in (rd("/proc/cpuinfo", "") or "").splitlines()
                if ln.startswith("model name")), "")
    mem = next((int(ln.split()[1]) for ln in (rd("/proc/meminfo", "") or "").splitlines()
                if ln.startswith("MemTotal")), 0)
    return {"model": (rd("/sys/class/dmi/id/product_name", "") or "").split("_")[0],
            "bios": rd("/sys/class/dmi/id/bios_version", ""), "cpu": cpu,
            "ram_gb": round(mem / 1048576), "kernel": os.uname().release}


class Plugin:
    # profiles: {"default": {...}, "<appid>": {...}}; a game uses its own profile if it has one
    def __init__(self):
        self.profiles = {"default": dict(DEFAULTS)}
        self.active = "default"
        self.game = ""
        self.names = {}  # appid -> game name, for display
        self.auto_update = True
        self.upd = {"latest": None, "error": "", "busy": False}

    @property
    def settings(self):
        return self.profiles[self.active]

    @settings.setter
    def settings(self, value):
        self.profiles[self.active] = value

    # ---------- persistence ----------
    def _path(self):
        return os.path.join(decky.DECKY_PLUGIN_SETTINGS_DIR, "settings.json")

    def _load(self):
        self.profiles, self.active = {"default": dict(DEFAULTS)}, "default"
        try:
            with open(self._path()) as f:
                saved = json.load(f)
        except (OSError, ValueError):
            return
        # v0.1 saved one flat dict: it becomes the default profile
        raw = saved.get("profiles") if "profiles" in saved else {"default": saved}
        for key, prof in raw.items():
            if isinstance(prof, dict):
                self.profiles[str(key)] = {**DEFAULTS, **{k: v for k, v in prof.items() if k in DEFAULTS}}
        self.profiles.setdefault("default", dict(DEFAULTS))
        self.names = {str(k): str(v) for k, v in saved.get("names", {}).items()}
        self.auto_update = bool(saved.get("auto_update", True))

    def _save(self):
        os.makedirs(os.path.dirname(self._path()), exist_ok=True)
        tmp = self._path() + ".tmp"
        with open(tmp, "w") as f:
            json.dump({"profiles": self.profiles, "names": self.names, "auto_update": self.auto_update}, f)
        os.replace(tmp, self._path())

    def _apply_all(self):
        for key in APPLY_ORDER:
            self._apply(key)

    def _snapshot(self):
        """Current hardware state as a complete profile (nothing left at None)."""
        s = self.settings
        cur = rd(PROFILE, "")
        gmin, gmax, _, _ = gpu_clocks()
        level = rd(f"{gpu_dir()}/power_dpm_force_performance_level", "auto") if gpu_dir() else "auto"
        epp = rd(f"{CPU}/cpu0/cpufreq/energy_performance_preference", "")
        maxb = int(rd(f"{LED}/max_brightness", "255") or 255)
        bright = int(rd(f"{LED}/brightness", "0") or 0)
        return {
            "profile": cur if cur in PROFILES else (s["profile"] if s["profile"] in PROFILES else "balanced"),
            "tdp_enabled": bool(s["tdp_enabled"]), "tdp": arm("ppt_pl1_spl", default=17),
            "epp": epp if epp in EPPS else "balance_performance",
            "boost": rd(f"{CPU}/cpufreq/boost") == "1", "smt": rd(f"{CPU}/smt/control") == "on",
            "gpu_manual": level == "manual", "gpu_min": gmin, "gpu_max": gmax,
            "led_on": bright > 0, "led_hue": s["led_hue"] if s["led_hue"] is not None else 0,
            "led_brightness": s["led_brightness"] if s["led_brightness"] is not None
            else (round(bright * 100 / maxb) or 100),
            "led_effect": s["led_effect"] or "static", "led_speed": s["led_speed"] or 2,
            "battery_limit": s["battery_limit"], "rumble": rumble_level(),
            "ambi_stick": bool(s.get("ambi_stick")),
        }

    # ---------- hardware ----------
    def _apply(self, key):
        s = self.settings
        if key == "profile" and s["profile"] in PROFILES:
            wr(PROFILE, s["profile"])
        elif key == "tdp_enabled":
            if s["tdp_enabled"] and s["tdp"] is not None:
                t = clamp(s["tdp"], arm("ppt_pl1_spl", "min_value", 7), arm("ppt_pl1_spl", "max_value", 30))
                # boost limits keep the firmware's own ratios (30/43/53 W)
                sppt = clamp(round(t * 1.43), arm("ppt_pl2_sppt", "min_value", 15), arm("ppt_pl2_sppt", "max_value", 43))
                fppt = clamp(round(t * 1.77), arm("ppt_pl3_fppt", "min_value", 15), arm("ppt_pl3_fppt", "max_value", 53))
                wr(f"{ARM}/ppt_pl1_spl/current_value", t)
                wr(f"{ARM}/ppt_pl2_sppt/current_value", sppt)
                wr(f"{ARM}/ppt_pl3_fppt/current_value", fppt)
                if s["epp"] in EPPS:  # the PPT write made asusd reset EPP
                    self._apply("epp")
            elif s["tdp_enabled"] is False:
                prof = s["profile"] if s["profile"] in PROFILES else "balanced"
                wr(PROFILE, prof)  # re-selecting a profile restores its firmware PPT
        elif key == "epp" and s["epp"] in EPPS:
            # stop asusd from overwriting EPP on every profile change
            run(["busctl", "--system", "set-property", "xyz.ljones.Asusd", "/xyz/ljones",
                 "xyz.ljones.Platform", "PlatformProfileLinkedEpp", "b", "false"])
            for f in glob.glob(p(f"{CPU}/cpu*/cpufreq/energy_performance_preference")):
                wr(f[len(ROOT):], s["epp"])
        elif key == "boost" and s["boost"] is not None:
            wr(f"{CPU}/cpufreq/boost", 1 if s["boost"] else 0)
        elif key == "smt" and s["smt"] is not None:
            wr(f"{CPU}/smt/control", "on" if s["smt"] else "off")
        elif key == "gpu_manual":
            d = gpu_dir()
            if not d:
                return
            if s["gpu_manual"]:
                _, _, lo, hi = gpu_clocks()
                mn = clamp(s["gpu_min"] if s["gpu_min"] is not None else lo, lo, hi)
                mx = clamp(s["gpu_max"] if s["gpu_max"] is not None else hi, mn, hi)
                wr(f"{d}/power_dpm_force_performance_level", "manual")
                wr(f"{d}/pp_od_clk_voltage", f"s 0 {mn}")
                wr(f"{d}/pp_od_clk_voltage", f"s 1 {mx}")
                wr(f"{d}/pp_od_clk_voltage", "c")
            elif s["gpu_manual"] is False:
                wr(f"{d}/power_dpm_force_performance_level", "manual")  # the kernel rejects "r" outside manual
                wr(f"{d}/pp_od_clk_voltage", "r")
                wr(f"{d}/pp_od_clk_voltage", "c")
                wr(f"{d}/power_dpm_force_performance_level", "auto")
        elif key == "led_on" and s["led_on"] is not None:
            effect = s["led_effect"] or "static"
            ambi_running = (s["led_on"] and effect == "ambilight" and self._effect_kind == "ambilight"
                            and self._effect_task and not self._effect_task.done())
            if not ambi_running:
                # restarting the capture reopens gamescope's PipeWire stream; doing that on every
                # slider step crashed gamescope, so a running ambilight capture is kept
                self._stop_effect()
            if s["led_on"]:
                level = s["led_brightness"] if s["led_brightness"] else 100  # 0 % would look "off"
                wr(f"{LED}/brightness", round(clamp(level, 0, 100) * int(rd(f"{LED}/max_brightness", "255")) / 100))
                if ambi_running:
                    return
                self._led_write(0)
                if effect != "static":
                    self._effect_kind = effect
                    self._effect_task = asyncio.get_running_loop().create_task(self._effect_loop())
            else:
                wr(f"{LED}/brightness", 0)
        elif key == "rumble" and s["rumble"] is not None and rumble_path():
            v = clamp(s["rumble"], 0, 100)
            wr(rumble_path(), f"{v} {v}")
        elif key == "battery_limit" and s["battery_limit"] is not None:
            v = str(clamp(s["battery_limit"], 20, 100))
            # Steam's steamos-manager owns the limit: left at -1 ("none") it writes 0 over anyone else's value
            try:
                run(as_user("busctl", "--user", "set-property", *SOM, "i", v))
            except KeyError:  # no desktop user (tests)
                pass
            run(["busctl", "--system", "set-property", "xyz.ljones.Asusd", "/xyz/ljones",
                 "xyz.ljones.Platform", "ChargeControlEndThreshold", "y", v])

    # ---------- LED effects ----------
    _effect_task = None
    _effect_kind = None

    def _led_write(self, t):
        s = self.settings
        zones = len((rd(f"{LED}/multi_index", "rgb") or "rgb").split())
        period = PERIODS.get(s["led_speed"] or 2, 3.0)
        if s["led_effect"] == "battery":  # green when full, red when empty
            colors = [hue_rgb(clamp(num(f"{BATDIR}/capacity", 1, 0) or 0, 0, 100) * 1.2)] * zones
        else:
            colors = led_frame(s["led_effect"] or "static", s["led_hue"] or 0, t, period, zones)
        wr(f"{LED}/multi_intensity", " ".join(map(str, colors)))

    async def _ambilight_loop(self):
        import pwd
        user = pwd.getpwuid(1000)
        # runs as the desktop user (gamescope's PipeWire session); clean env, Decky's LD_LIBRARY_PATH breaks gst
        cmd = ["runuser", "-u", user.pw_name, "--", "env", "-i", f"XDG_RUNTIME_DIR=/run/user/{user.pw_uid}",
               f"HOME={user.pw_dir}", "PATH=/usr/bin:/bin", *AMBI_CMD]
        size, cur = AMBI_W * AMBI_H * 3, None
        while True:
            proc = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.PIPE, start_new_session=True,
                                                        stderr=asyncio.subprocess.DEVNULL, env={"PATH": "/usr/bin:/bin"})
            try:
                last = 0.0
                while True:
                    frame = await proc.stdout.readexactly(size)
                    if time.monotonic() - last < 1 / FPS:  # gamescope sends every frame (~90/s): keep 15
                        continue
                    last = time.monotonic()
                    target = ambi_colors(frame, stick=bool(self.settings.get("ambi_stick")))
                    a = AMBI_SMOOTH.get(self.settings["led_speed"] or 2, 0.35)
                    cur = target if cur is None else [tuple(o + (n - o) * a for o, n in zip(oc, nc))
                                                      for oc, nc in zip(cur, target)]
                    wr(f"{LED}/multi_intensity",
                       " ".join(str((round(r) << 16) | (round(g) << 8) | round(b)) for r, g, b in cur))
            except asyncio.IncompleteReadError:
                pass  # no game stream (yet): retry below
            finally:
                if proc.returncode is None:
                    try:  # the whole group: killing runuser alone would leave gst-launch running
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    await proc.wait()
            await asyncio.sleep(2)

    async def _effect_loop(self):
        if self.settings["led_effect"] == "ambilight":
            return await self._ambilight_loop()
        start = time.monotonic()
        while True:
            self._led_write(time.monotonic() - start)
            await asyncio.sleep(5 if self.settings["led_effect"] == "battery" else 1 / FPS)

    def _stop_effect(self):
        if self._effect_task:
            self._effect_task.cancel()
            self._effect_task = None
            self._effect_kind = None

    # ---------- called from the UI ----------
    async def get_state(self):
        s = self.settings
        gmin, gmax, glo, ghi = gpu_clocks()
        level = rd(f"{gpu_dir()}/power_dpm_force_performance_level", "auto") if gpu_dir() else "auto"
        maxb = int(rd(f"{LED}/max_brightness", "255") or 255)
        return {
            "profile": rd(PROFILE, ""),
            "tdp_enabled": bool(s["tdp_enabled"]),
            "tdp": arm("ppt_pl1_spl", default=17),
            "tdp_min": arm("ppt_pl1_spl", "min_value", 7), "tdp_max": arm("ppt_pl1_spl", "max_value", 30),
            "epp": rd(f"{CPU}/cpu0/cpufreq/energy_performance_preference", ""),
            "boost": rd(f"{CPU}/cpufreq/boost") == "1",
            "smt": rd(f"{CPU}/smt/control") == "on",
            "gpu_manual": level == "manual", "gpu_min": gmin, "gpu_max": gmax, "gpu_lo": glo, "gpu_hi": ghi,
            "led_on": s["led_on"] if s["led_on"] is not None else int(rd(f"{LED}/brightness", "0") or 0) > 0,
            "led_hue": s["led_hue"] if s["led_hue"] is not None else 0,
            "led_brightness": s["led_brightness"] or round(int(rd(f"{LED}/brightness", "0") or 0) * 100 / maxb) or 100,
            "battery_limit": int(rd(BAT, "100") or 100) or 100,
            "rumble": rumble_level(), "has_rumble": rumble_path() is not None,
            "game": self.game, "game_name": self.names.get(self.game, ""),
            "per_game": self.active != "default",
            "led_effect": s["led_effect"] or "static", "led_speed": s["led_speed"] or 2,
            "ambi_stick": bool(s.get("ambi_stick")),
            "download": self.download is not None, "device": self._device,
        }

    async def get_status(self):
        return read_status()

    # ---------- download mode: screen and lights off, quiet profile; any button brings it back ----------
    download = None
    _device = None
    _watch = None

    async def set_download(self, on):
        bl = backlight()
        if on and self.download is None:
            self.download = {"bl": rd(bl) if bl else None}
            self._stop_effect()
            wr(f"{LED}/brightness", 0)
            if bl:
                wr(bl, 0)
            wr(PROFILE, "quiet")
            self._watch = asyncio.get_running_loop().create_task(self._wake_on_input())
        elif not on and self.download is not None:
            saved, self.download = self.download, None
            if self._watch and self._watch is not asyncio.current_task():
                self._watch.cancel()
            self._watch = None
            if bl and saved["bl"]:
                wr(bl, saved["bl"])
            self._apply_all()  # profile, TDP and lights as they were
        return await self.get_state()

    async def _wake_on_input(self):
        import struct
        await asyncio.sleep(1.5)  # ignore the release of the button that turned it on
        loop, fds, pressed = asyncio.get_running_loop(), [], asyncio.Event()

        def readable(fd):
            try:
                data = os.read(fd, 24 * 64)
            except OSError:
                return
            for i in range(0, len(data) - 23, 24):
                typ, _code, val = struct.unpack_from("HHi", data, i + 16)
                if typ == 1 and val == 1:  # EV_KEY press
                    pressed.set()
        try:
            for path in glob.glob("/dev/input/event*"):
                try:
                    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
                except OSError:
                    continue
                fds.append(fd)
                loop.add_reader(fd, readable, fd)
            await pressed.wait()
        finally:
            for fd in fds:
                loop.remove_reader(fd)
                os.close(fd)
        await self.set_download(False)

    async def set_value(self, key, value):
        """Validate one UI change, save it, apply it, return the fresh state."""
        if key not in DEFAULTS:
            return await self.get_state()
        if key in ("profile",) and value not in PROFILES:
            return await self.get_state()
        if key == "epp" and value not in EPPS:
            return await self.get_state()
        if key == "led_effect" and value not in EFFECTS:
            return await self.get_state()
        if key in ("tdp_enabled", "boost", "smt", "gpu_manual", "led_on", "ambi_stick"):
            value = bool(value)
        elif key not in ("profile", "epp", "led_effect"):
            try:
                value = int(value)
            except (TypeError, ValueError):
                return await self.get_state()
        self.settings[key] = value
        if key == "battery_limit":  # a battery setting, not a game one
            for prof in self.profiles.values():
                prof[key] = value
        if key == "tdp_enabled" and value and self.settings["tdp"] is None:
            self.settings["tdp"] = arm("ppt_pl1_spl", default=17)  # start from the current limit
        # a slider moved: make its toggle effective and re-apply the group
        group = {"tdp": "tdp_enabled", "gpu_min": "gpu_manual", "gpu_max": "gpu_manual",
                 "led_hue": "led_on", "led_brightness": "led_on",
                 "led_effect": "led_on", "led_speed": "led_on"}.get(key, key)
        if group != key:
            self.settings[group] = True
        if key == "profile" and self.settings["tdp_enabled"]:
            self.settings["tdp_enabled"] = False  # choosing a profile hands TDP back to it
        self._save()
        self._apply(group)
        return await self.get_state()

    async def set_game(self, appid, name=""):
        """Called by the UI when a game starts ("" when back to the library)."""
        self.game = str(appid or "")
        if self.game and name:
            self.names[self.game] = str(name)[:100]
        target = self.game if self.game in self.profiles else "default"
        if target != self.active:
            self.active = target
            self._apply_all()
            decky.logger.info(f"profile -> {target} ({self.names.get(target, '')})")
        return await self.get_state()

    async def set_game_profile(self, enabled):
        """Give the running game its own profile (a copy of the current settings) or remove it."""
        if not self.game:
            return await self.get_state()
        if enabled and self.game not in self.profiles:
            snap = self._snapshot()
            # make the default profile complete too, so leaving the game restores everything
            default = self.profiles["default"]
            for k, v in snap.items():
                if default[k] is None:
                    default[k] = v
            self.profiles[self.game] = snap
            self.active = self.game
        elif not enabled and self.game in self.profiles:
            del self.profiles[self.game]
            self.active = "default"
            self._apply_all()
        self._save()
        return await self.get_state()

    async def reset(self):
        """Forget every setting and every game profile; hand control back to Steam/asusd."""
        self.settings.update(tdp_enabled=False, gpu_manual=False)
        self._apply("tdp_enabled")
        self._apply("gpu_manual")
        battery = self.settings["battery_limit"]
        self.profiles, self.active = {"default": dict(DEFAULTS, battery_limit=battery)}, "default"
        self._save()
        return await self.get_state()

    # ---------- ProtonDB suggestions ----------
    def _pdb_path(self):
        return os.path.join(decky.DECKY_PLUGIN_SETTINGS_DIR, "protondb.json")

    def _pdb_index(self):
        if getattr(self, "_pdb", None) is None:
            try:
                with open(self._pdb_path()) as f:
                    self._pdb = json.load(f)
            except (OSError, ValueError):
                self._pdb = {}
        return self._pdb

    async def pdb_update(self):
        """Download the newest ProtonDB dump and rebuild the index (about a minute)."""
        os.makedirs(decky.DECKY_PLUGIN_SETTINGS_DIR, exist_ok=True)
        tmp = os.path.join(decky.DECKY_PLUGIN_SETTINGS_DIR, "protondb-dump.tar.gz")
        try:
            self._pdb = await asyncio.get_running_loop().run_in_executor(
                None, protondb.update, self._pdb_path(), tmp, decky.logger.info)
            return {"ok": True, "source": self._pdb["source"], "games": len(self._pdb["games"])}
        except Exception as e:
            decky.logger.error(f"ProtonDB update: {e}")
            return {"ok": False, "error": str(e)}

    async def pdb_suggest(self, appid, current=""):
        """Tier, Proton versions and launch options players used for this game."""
        idx = self._pdb_index()
        out = protondb.suggest(idx.get("games", {}).get(str(appid)), current)
        out["source"] = idx.get("source", "")
        out["summary"] = await asyncio.get_running_loop().run_in_executor(None, protondb.summary, appid)
        return out

    async def pdb_merge(self, current, toks):
        return protondb.merge(current, [str(t) for t in toks][:20])

    # ---------- OptiScaler: low-CPU frame-gen pacing, per game ----------
    def _opti_ini(self, appid):
        import pwd
        return optiscaler.find_ini(os.path.join(pwd.getpwuid(1000).pw_dir, ".local/share/Steam"), appid)

    async def opti_info(self, appid):
        path = await asyncio.get_running_loop().run_in_executor(None, self._opti_ini, appid)
        return {"found": bool(path), "pacing": optiscaler.pacing(path) if path else None}

    async def set_opti_pacing(self, appid, on):
        path = await asyncio.get_running_loop().run_in_executor(None, self._opti_ini, appid)
        if not path or optiscaler.pacing(path) is None:
            return {"found": bool(path), "pacing": None}
        decky.logger.info(f"OptiScaler pacing {'on' if on else 'off'}: {path}")
        return {"found": True, "pacing": optiscaler.set_pacing(path, bool(on))}

    # ---------- lifecycle ----------
    async def _main(self):
        self._load()
        self._apply_all()
        self._device = device_info()
        self._guard = asyncio.get_running_loop().create_task(self._guard_loop())
        self._updates = asyncio.get_running_loop().create_task(self._update_loop())
        decky.logger.info(f"ROG Ally plugin loaded: {len(self.profiles) - 1} game profile(s)")

    # ---------- self-update from GitHub releases ----------
    def _upd_state(self):
        lat = self.upd["latest"]
        return {"version": VERSION, "latest": lat and lat[0], "auto": self.auto_update, "error": self.upd["error"],
                "busy": self.upd["busy"], "newer": bool(lat and updater.vtuple(lat[0]) > updater.vtuple(VERSION))}

    async def update_info(self):
        return self._upd_state()

    async def update_check(self):
        loop = asyncio.get_running_loop()
        try:
            self.upd["latest"] = await loop.run_in_executor(None, updater.latest)
            self.upd["error"] = "" if self.upd["latest"] else "aucune version publiée"
        except Exception as e:  # network or GitHub API trouble: report, never crash the plugin
            self.upd["error"] = f"vérification impossible : {e}"
        return self._upd_state()

    async def update_install(self):
        st = self._upd_state()
        if not st["newer"] or self.upd["busy"]:
            return st
        self.upd["busy"] = True
        loop = asyncio.get_running_loop()
        try:
            _, zip_url, sha_url = self.upd["latest"]
            data = await loop.run_in_executor(None, updater.download, zip_url)
            sha = (await loop.run_in_executor(None, updater.download, sha_url)).decode()
            v = await loop.run_in_executor(None, updater.install, data, sha, HERE)
            decky.logger.info(f"updated to {v}, restarting Decky")
            # restart from outside this process, a few seconds later, so this call can answer first
            run(["systemd-run", "--on-active=3", "systemctl", "restart", "plugin_loader"])
            self.upd["error"] = ""
        except Exception as e:
            self.upd["error"] = f"échec de la mise à jour : {e}"
            decky.logger.error(self.upd["error"])
        finally:
            self.upd["busy"] = False
        return {**self._upd_state(), "installed": not self.upd["error"]}

    async def set_auto_update(self, on):
        self.auto_update = bool(on)
        self._save()
        return self._upd_state()

    async def _update_loop(self):
        await asyncio.sleep(90)  # let Steam and the network settle after boot
        while True:
            await self.update_check()
            if self.auto_update and self._upd_state()["newer"] and not self.game:  # never mid-game
                await self.update_install()
            # an update waiting for the game to close is retried hourly, otherwise check daily
            await asyncio.sleep(3600 if self._upd_state()["newer"] else 24 * 3600)

    async def _guard_loop(self):
        """Steam rewrites the charge limit (session start, resume): put ours back."""
        while True:
            await asyncio.sleep(30)
            lim = self.settings["battery_limit"]
            if lim is not None and num(BAT, 1, 0) != clamp(lim, 20, 100):
                decky.logger.info(f"charge limit was {rd(BAT)}, restoring {lim}")
                self._apply("battery_limit")

    async def _unload(self):
        for t in (getattr(self, "_guard", None), getattr(self, "_updates", None)):
            if t:
                t.cancel()
        if self.download is not None:
            await self.set_download(False)
        self._stop_effect()
