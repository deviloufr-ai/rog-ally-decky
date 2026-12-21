"""Self-test of main.py against a fake sysfs tree. Run: python3 test_main.py"""
import asyncio
import logging
import os
import sys
import tempfile
import types

root = tempfile.mkdtemp()
settings_dir = tempfile.mkdtemp()
os.environ["ROGALLY_SYSROOT"] = root
sys.modules["decky"] = types.SimpleNamespace(logger=logging.getLogger("t"), DECKY_PLUGIN_SETTINGS_DIR=settings_dir)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def put(path, text):
    full = root + path
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "w") as f:
        f.write(text)


def get(path):
    with open(root + path) as f:
        return f.read()


ARM = "/sys/class/firmware-attributes/asus-armoury/attributes"
for name, cur, lo, hi in [("ppt_pl1_spl", 30, 7, 30), ("ppt_pl2_sppt", 43, 15, 43), ("ppt_pl3_fppt", 53, 15, 53)]:
    put(f"{ARM}/{name}/current_value", str(cur))
    put(f"{ARM}/{name}/min_value", str(lo))
    put(f"{ARM}/{name}/max_value", str(hi))
put("/sys/firmware/acpi/platform_profile", "balanced")
for c in range(2):
    put(f"/sys/devices/system/cpu/cpu{c}/cpufreq/energy_performance_preference", "performance")
put("/sys/devices/system/cpu/cpufreq/boost", "1")
put("/sys/devices/system/cpu/smt/control", "on")
G = "/sys/class/drm/card1/device"
put(f"{G}/pp_od_clk_voltage", "OD_SCLK:\n0:        800Mhz\n1:       2700Mhz\nOD_RANGE:\nSCLK:     800Mhz       2700Mhz\n")
put(f"{G}/power_dpm_force_performance_level", "auto")
L = "/sys/class/leds/ally:rgb:joystick_rings"
put(f"{L}/brightness", "0")
put(f"{L}/max_brightness", "255")
put(f"{L}/multi_index", "rgb rgb rgb rgb")
put(f"{L}/multi_intensity", "0 0 0 0")
put("/sys/class/power_supply/BAT0/charge_control_end_threshold", "80")

import main  # noqa: E402

cmds = []
main.run = cmds.append
pl = main.Plugin()


async def t():
    await pl._main()  # nothing saved: must not touch anything
    assert get("/sys/firmware/acpi/platform_profile") == "balanced" and get(f"{ARM}/ppt_pl1_spl/current_value") == "30"
    assert cmds == []

    st = await pl.get_state()
    assert st["tdp"] == 30 and st["gpu_max"] == 2700 and st["battery_limit"] == 80 and st["boost"] and st["smt"]

    st = await pl.set_value("tdp", 18)
    assert st["tdp_enabled"] and get(f"{ARM}/ppt_pl1_spl/current_value") == "18"
    assert get(f"{ARM}/ppt_pl2_sppt/current_value") == "26" and get(f"{ARM}/ppt_pl3_fppt/current_value") == "32"
    await pl.set_value("tdp", 3)  # clamped to min
    assert get(f"{ARM}/ppt_pl1_spl/current_value") == "7" and get(f"{ARM}/ppt_pl2_sppt/current_value") == "15"

    await pl.set_value("epp", "balance_power")
    assert get("/sys/devices/system/cpu/cpu1/cpufreq/energy_performance_preference") == "balance_power"
    assert any("PlatformProfileLinkedEpp" in c for c in cmds)
    await pl.set_value("epp", "rm -rf /")  # rejected
    assert get("/sys/devices/system/cpu/cpu0/cpufreq/energy_performance_preference") == "balance_power"
    await pl.set_value("evil_key", 1)
    assert "evil_key" not in pl.settings

    await pl.set_value("profile", "quiet")
    assert get("/sys/firmware/acpi/platform_profile") == "quiet" and pl.settings["tdp_enabled"] is False

    await pl.set_value("boost", False)
    await pl.set_value("smt", False)
    assert get("/sys/devices/system/cpu/cpufreq/boost") == "0" and get("/sys/devices/system/cpu/smt/control") == "off"

    await pl.set_value("gpu_max", 1600)
    assert get(f"{G}/power_dpm_force_performance_level") == "manual"
    assert get(f"{G}/pp_od_clk_voltage") == "c"  # last write is the commit
    await pl.set_value("gpu_manual", False)
    assert get(f"{G}/power_dpm_force_performance_level") == "auto"

    await pl.set_value("led_hue", 120)  # pure green, brightness default 100 %
    assert get(f"{L}/multi_intensity") == " ".join([str(0x00FF00)] * 4) and get(f"{L}/brightness") == "255"
    await pl.set_value("led_brightness", 50)
    assert get(f"{L}/brightness") == "128"
    await pl.set_value("led_effect", "wave")
    assert pl._effect_task is not None
    await asyncio.sleep(0.2)  # the loop is writing frames
    zones_now = get(f"{L}/multi_intensity").split()
    assert len(set(zones_now)) == 4  # wave: four different colours
    await pl.set_value("led_effect", "disco")  # rejected
    assert pl.settings["led_effect"] == "wave"
    await pl.set_value("led_on", False)
    assert get(f"{L}/brightness") == "0" and pl._effect_task is None
    await pl.set_value("led_effect", "static")
    assert pl._effect_task is None
    await pl.set_value("led_on", False)
    # pure frame maths
    assert main.led_frame("breathe", 0, 0, 3, 4) == [0] * 4  # dark at the start of a breath
    assert main.led_frame("breathe", 0, 1.5, 3, 4) == [0xFF0000] * 4  # full red mid-cycle
    assert main.led_frame("flash", 120, 2, 3, 4) == [0] * 4
    assert main.led_frame("rainbow", 0, 1, 3, 1) == [0x00FF00]  # a third of the way: green

    await pl.set_value("battery_limit", 85)
    assert cmds[-1][-3:] == ["ChargeControlEndThreshold", "y", "85"]
    # steamos-manager gets it first (as the desktop user), else Steam writes 0 over it
    import pwd
    try:
        pwd.getpwuid(1000)
        has_user = True
    except KeyError:  # CI runner: no uid 1000, so only asusd is called
        has_user = False
    if has_user:
        assert cmds[-2][:2] == ["runuser", "-u"] and cmds[-2][-7:] == ["busctl", "--user", "set-property", *main.SOM, "i", "85"][-7:]

    # persistence: a fresh plugin re-applies saved settings at boot
    put(f"{ARM}/ppt_pl1_spl/current_value", "30")
    put("/sys/devices/system/cpu/cpufreq/boost", "1")
    pl2 = main.Plugin()
    await pl2._main()
    assert get("/sys/firmware/acpi/platform_profile") == "quiet" and get("/sys/devices/system/cpu/cpufreq/boost") == "0"
    assert get(f"{ARM}/ppt_pl1_spl/current_value") == "30"  # tdp_enabled is off since the profile was chosen

    st = await pl2.reset()
    assert pl2.settings == dict(main.DEFAULTS, battery_limit=85) and get(f"{G}/power_dpm_force_performance_level") == "auto"

    # ---- per-game profiles ----
    pl3 = main.Plugin()
    await pl3._main()
    await pl3.set_value("led_hue", 0)  # red rings in the default profile
    put("/sys/devices/system/cpu/cpufreq/boost", "1")
    st = await pl3.set_game_profile(True)  # no game running: refused
    assert not st["per_game"]
    st = await pl3.set_game("1234", "BioShock")
    assert st["game_name"] == "BioShock" and not st["per_game"]
    st = await pl3.set_game_profile(True)
    assert st["per_game"] and pl3.profiles["default"]["boost"] is True  # default made complete
    await pl3.set_value("tdp", 15)
    await pl3.set_value("boost", False)
    await pl3.set_value("led_hue", 240)  # blue for this game
    await pl3.set_value("battery_limit", 90)  # global, not per game
    assert get(f"{L}/multi_intensity").split()[0] == str(0x0000FF)
    assert all(pr["battery_limit"] == 90 for pr in pl3.profiles.values())

    st = await pl3.set_game("", "")  # back to the library: default restored
    assert not st["per_game"] and get("/sys/devices/system/cpu/cpufreq/boost") == "1"
    assert get(f"{L}/multi_intensity").split()[0] == str(0xFF0000)
    assert get("/sys/firmware/acpi/platform_profile") == "quiet"  # tdp off in default: profile PPT back

    await pl3.set_game("1234", "BioShock")  # game again: its profile comes back
    assert get(f"{ARM}/ppt_pl1_spl/current_value") == "15" and get("/sys/devices/system/cpu/cpufreq/boost") == "0"
    await pl3.set_game("999", "Autre jeu")  # game without profile: default
    assert get("/sys/devices/system/cpu/cpufreq/boost") == "1"

    pl4 = main.Plugin()  # profiles survive a restart
    await pl4._main()
    assert "1234" in pl4.profiles and pl4.names["1234"] == "BioShock" and pl4.active == "default"
    await pl4.set_game("1234")
    assert (await pl4.set_game_profile(False))["per_game"] is False and "1234" not in pl4.profiles
    print("OK")


asyncio.run(t())


async def t_zero_brightness():
    # regression: brightness saved at 0 made the toggle flip back off
    pl = main.Plugin()
    await pl._main()
    await pl.set_value("led_brightness", 0)
    await pl.set_value("led_on", False)
    st = await pl.set_value("led_on", True)
    assert st["led_on"] and get(f"{L}/brightness") == "255" and st["led_brightness"] == 100
    await pl.set_value("led_on", False)
    print("OK zero-brightness")


asyncio.run(t_zero_brightness())


def t_ambi():
    w, h = main.AMBI_W, main.AMBI_H
    px = []
    for y in range(h):
        for x in range(w):
            if x < w // 4:
                px.append((255, 0, 0) if y < h // 2 else (0, 255, 0))  # left: red top, green bottom
            elif x >= w - w // 4:
                px.append((0, 0, 128))  # right: dark blue
            else:
                px.append((255, 255, 255))  # centre is ignored
    z = main.ambi_colors(bytes(c for p in px for c in p))
    assert [tuple(round(c) for c in col) for col in z] == [(0, 255, 0), (255, 0, 0), (0, 0, 205), (0, 0, 205)], z
    # stick mode: only the ring-sized squares count (left one high, right one low)
    (lx, ly), (rx, ry) = main.ambi_areas(w, h, stick=True)
    assert lx.start == 0 and rx.stop == w and len(lx) == len(ly) == h // 3 and ly.start < ry.start
    px = [(255, 0, 0) if (x in lx and y in ly) or (x in rx and y in ry) else (0, 0, 255)
          for y in range(h) for x in range(w)]
    z = main.ambi_colors(bytes(c for p in px for c in p), stick=True)
    assert all(round(c[0]) == 255 and round(c[2]) == 0 for c in z), z
    print("OK ambilight")


t_ambi()


async def t_rumble():
    put("/sys/bus/hid/devices/0003:0B05:1B4C.0011/vibration_intensity", "100 100")
    pl = main.Plugin()
    await pl._main()
    st = await pl.get_state()
    assert st["has_rumble"] and st["rumble"] == 100
    st = await pl.set_value("rumble", 0)
    assert get("/sys/bus/hid/devices/0003:0B05:1B4C.0011/vibration_intensity") == "0 0" and st["rumble"] == 0
    await pl.set_value("rumble", 250)  # clamped
    assert get("/sys/bus/hid/devices/0003:0B05:1B4C.0011/vibration_intensity") == "100 100"
    print("OK rumble")


asyncio.run(t_rumble())


async def t_ambi_keep():
    # brightness steps must not restart a running ambilight capture (that crashed gamescope)
    pl = main.Plugin()
    await pl._main()
    started = []

    async def fake_loop():
        started.append(1)
        await asyncio.sleep(3600)
    pl._effect_loop = fake_loop
    await pl.set_value("led_effect", "ambilight")
    await asyncio.sleep(0)
    task = pl._effect_task
    for v in (20, 40, 60):
        await pl.set_value("led_brightness", v)
    await asyncio.sleep(0)
    assert pl._effect_task is task and not task.cancelled() and len(started) == 1, (started, task)
    assert get(main.LED + "/brightness") == str(round(60 * int(get(main.LED + "/max_brightness")) / 100))
    await pl.set_value("led_effect", "rainbow")  # a real effect change still restarts
    await asyncio.sleep(0)
    assert pl._effect_task is not task and len(started) == 2
    pl._stop_effect()
    print("OK ambilight keep")


asyncio.run(t_ambi_keep())


async def t_status_download():
    B = main.BATDIR
    for f, v in [("energy_full", "68064000"), ("energy_full_design", "80000000"), ("energy_now", "34032000"),
                 ("power_now", "11168000"), ("status", "Discharging"), ("capacity", "50"), ("cycle_count", "3")]:
        put(f"{B}/{f}", v)
    for n, name, files in [(0, "k10temp", {"temp1_input": "68125"}), (1, "amdgpu", {"temp1_input": "64000", "freq1_input": "2100000000"}),
                           (2, "asus", {"fan1_input": "3200"})]:
        put(f"/sys/class/hwmon/hwmon{n}/name", name)
        for f, v in files.items():
            put(f"/sys/class/hwmon/hwmon{n}/{f}", v)
    st = main.read_status()
    assert (st["cpu_temp"], st["gpu_temp"], st["gpu_mhz"], st["fan_rpm"]) == (68, 64, 2100, 3200), st
    assert st["health"] == 85 and st["watts"] == 11.2 and st["hours_left"] == 3.0 and st["energy_full"] == 68.1, st

    # battery effect: half charge -> hue 60 (yellow)
    pl = main.Plugin()
    await pl._main()
    await pl.set_value("led_effect", "battery")
    assert get(main.LED + "/multi_intensity").split() == [str(main.hue_rgb(60))] * 4

    # download mode: backlight and LEDs off, quiet profile; leaving restores the backlight
    put("/sys/class/backlight/amdgpu_bl1/brightness", "2162")
    put("/sys/firmware/acpi/platform_profile", "balanced")
    await pl.set_value("profile", "balanced")
    st = await pl.set_download(True)
    assert st["download"] and get("/sys/class/backlight/amdgpu_bl1/brightness") == "0"
    assert get(main.LED + "/brightness") == "0" and get("/sys/firmware/acpi/platform_profile") == "quiet"
    st = await pl.set_download(False)
    assert not st["download"] and get("/sys/class/backlight/amdgpu_bl1/brightness") == "2162"
    assert get("/sys/firmware/acpi/platform_profile") == "balanced" and get(main.LED + "/brightness") != "0"
    pl._stop_effect()
    print("OK status, battery effect, download")


asyncio.run(t_status_download())
