"""Find a Steam game's OptiScaler.ini and toggle its low-CPU FSR frame-gen pacing.

OptiScaler's default pacing spin-waits on two threads (~1.4 cores), which at a low TDP takes
power from the GPU: on the Ally it halved the GPU clock in Shadow of the Tomb Raider.
"""
import os
import re

KEYS = ("FPTHybridSpin", "FPTWaitForSingleObjectOnFence")


def libraries(steam):
    """Steam library folders (the main one first)."""
    out = [steam]
    try:
        with open(os.path.join(steam, "steamapps", "libraryfolders.vdf"), encoding="utf-8", errors="replace") as f:
            out += re.findall(r'"path"\s+"([^"]+)"', f.read())
    except OSError:
        pass
    return list(dict.fromkeys(os.path.realpath(p) for p in out))


def find_ini(steam, appid):
    """Path of the game's OptiScaler.ini, or None."""
    for lib in libraries(steam):
        try:
            with open(os.path.join(lib, "steamapps", f"appmanifest_{int(appid)}.acf"), encoding="utf-8", errors="replace") as f:
                m = re.search(r'"installdir"\s+"([^"]+)"', f.read())
        except (OSError, ValueError):
            continue
        if not m:
            continue
        top = os.path.join(lib, "steamapps", "common", m.group(1))
        for root, dirs, files in os.walk(top):
            if "OptiScaler.ini" in files:
                return os.path.join(root, "OptiScaler.ini")
            if root.count(os.sep) - top.count(os.sep) >= 3:  # the dll sits next to the exe, never deep
                dirs[:] = []
    return None


def pacing(path):
    """True/False for the low-CPU pacing, None if this OptiScaler has no such keys (older than 0.9.5)."""
    try:
        with open(path, encoding="utf-8", errors="surrogateescape") as f:
            text = f.read()
    except OSError:
        return None
    vals = [re.search(rf"^{k}\s*=\s*(\S*)", text, re.M) for k in KEYS]
    if not all(vals):
        return None
    return all(v.group(1).lower() == "true" for v in vals)


def set_pacing(path, on):
    """Write both keys (true, or auto = OptiScaler's default), keeping the file's own `Key = value` style."""
    with open(path, encoding="utf-8", errors="surrogateescape") as f:
        text = f.read()
    for k in KEYS:
        text = re.sub(rf"^({k}\s*=\s*)\S*", rf"\g<1>{'true' if on else 'auto'}", text, flags=re.M)
    with open(path, "w", encoding="utf-8", errors="surrogateescape") as f:  # in place: keeps owner and mode
        f.write(text)
    return pacing(path)
