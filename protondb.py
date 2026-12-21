"""ProtonDB launch-option suggestions, from the public monthly dump (github.com/bdefore/protondb-data, ODbL).

update(): download the newest dump and reduce it to a small per-game index.
suggest(): the options AMD players with a working game used most, and the Proton versions they ran.
merge(): add chosen options to the game's current launch options without touching what is already there.
"""
import collections
import hashlib
import io
import json
import os
import re
import shlex
import ssl
import tarfile
import time
import urllib.request

LIST_URL = "https://api.github.com/repos/bdefore/protondb-data/contents/reports"
SUMMARY_URL = "https://www.protondb.com/api/v1/reports/summaries/{}.json"
MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
RECENT = 2 * 365 * 86400  # older reports describe Proton versions and workarounds that no longer matter
ENV_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
# debugging, NVIDIA-only, overlays, or already default on Bazzite: not worth suggesting
NOISE_ENV = {"PROTON_LOG", "PROTON_ENABLE_NVAPI", "PROTON_HIDE_NVIDIA_GPU", "DXVK_ENABLE_NVAPI", "DXVK_ASYNC",
             "DXVK_STATE_CACHE", "DXVK_HUD", "AMD_VULKAN_ICD", "MANGOHUD", "MANGOHUD_CONFIG", "LD_PRELOAD",
             "ENABLE_VKBASALT", "PROTON_USE_SECCOMP", "PROTON_ENABLE_NGX_UPDATER", "DXVK_NVAPIHACK",
             "VKD3D_DEBUG", "WINEDEBUG", "RADV_PERFTEST", "PROTON_DUMP_DEBUG_COMMANDS", "STEAM_COMPAT_DATA_PATH"}
AMD_HINTS = ("amd", "radeon", "vangogh", "radv")
UA = {"User-Agent": "rog-ally-decky"}
# Decky's bundled Python ships without CA certificates: use the system's (verification stays on)
CA = next((f for f in ("/etc/ssl/certs/ca-certificates.crt", "/etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem")
           if os.path.exists(f)), None)
SSL = ssl.create_default_context(cafile=CA)


def get(url, timeout):
    return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout, context=SSL)


def parse(opts):
    """Split launch options into (env assignments, game arguments); wrappers like gamemoderun are dropped."""
    try:
        toks = shlex.split(opts or "")
    except ValueError:
        toks = (opts or "").split()
    if "%command%" in toks:
        k = toks.index("%command%")
        before, after = toks[:k], toks[k + 1:]
    else:  # no %command%: Steam appends everything to the game's command line
        before, after = [t for t in toks if ENV_RE.match(t)], [t for t in toks if not ENV_RE.match(t)]
    env = []
    for t in before:  # only leading assignments: after a wrapper they are that wrapper's arguments
        if not ENV_RE.match(t):
            break
        env.append(t)
    args = [t for t in after if t.startswith(("-", "+"))]
    return env, args


def useful(tok):
    return not (ENV_RE.match(tok) and (tok.split("=", 1)[0] in NOISE_ENV or tok.split("=", 1)[0].startswith("__GL_")))


def proton_label(r):
    v = r.get("variant")
    if v == "ge":
        return r.get("customProtonVersion") or "GE-Proton"
    if v in ("official", "older") and r.get("protonVersion") not in (None, "", "Default"):
        return "Proton " + r["protonVersion"]
    return {"official": "Proton (défaut)", "experimental": "Proton Experimental", "native": "Natif Linux"}.get(v)


def iter_reports(text):
    """Yield the objects of a huge top-level JSON array without loading it all."""
    dec, buf, i = json.JSONDecoder(), text.read(1 << 20), 0
    i = buf.index("[") + 1
    while True:
        while i < len(buf) and buf[i] in " \n\r\t,":
            i += 1
        if i < len(buf) and buf[i] == "]":
            return
        try:
            obj, i = dec.raw_decode(buf, i)
        except ValueError:
            more = text.read(1 << 20)
            if not more:
                return
            buf, i = buf[i:] + more, 0
            continue
        yield obj


def build_index(reports, now=None):
    """{appid: {"n": recent working AMD reports, "opts": [[tok, count]...], "proton": [[label, count]...]}}"""
    since = (now or time.time()) - RECENT
    games = collections.defaultdict(lambda: [0, collections.Counter(), collections.Counter()])
    for o in reports:
        r = o.get("responses") or {}
        gpu = str((o.get("systemInfo") or {}).get("gpu", "")).lower()
        app = str(((o.get("app") or {}).get("steam") or {}).get("appId", ""))
        if (not app.isdigit() or r.get("verdict") != "yes" or (o.get("timestamp") or 0) < since
                or not any(h in gpu for h in AMD_HINTS)):
            continue
        g = games[app]
        g[0] += 1
        env, args = parse(r.get("launchOptions", ""))
        g[1].update({t for t in env + args if useful(t)})
        label = proton_label(r)
        if label:
            g[2][label] += 1
    out = {}
    for app, (n, opts, protons) in games.items():
        top = [[t, c] for t, c in opts.most_common(10) if c >= 2]
        if top or protons:
            out[app] = {"n": n, "opts": top, "proton": [list(x) for x in protons.most_common(3)]}
    return out


def newest_dump():
    """(name, download_url, git blob sha) of the newest monthly file."""
    with get(LIST_URL, 30) as f:
        files = json.load(f)

    def key(e):
        m = re.match(r"reports_([a-z]{3})\d+_(\d{4})\.tar\.gz$", e["name"])
        return (int(m[2]), MONTHS.index(m[1])) if m and m[1] in MONTHS else (0, 0)
    best = max(files, key=key)
    return best["name"], best["download_url"], best["sha"], best["size"]


def update(index_path, tmp_path, log=print):
    name, url, sha, size = newest_dump()
    log(f"ProtonDB: downloading {name} ({size // 1_000_000} MB)")
    h = hashlib.sha1(f"blob {size}\0".encode())
    with get(url, 60) as src, open(tmp_path, "wb") as dst:
        while chunk := src.read(1 << 20):
            h.update(chunk)
            dst.write(chunk)
    if h.hexdigest() != sha:
        raise ValueError(f"{name}: checksum mismatch")
    with tarfile.open(tmp_path) as t:
        member = next(m for m in t if m.name.endswith(".json"))
        text = io.TextIOWrapper(t.extractfile(member), encoding="utf-8")
        games = build_index(iter_reports(text))
    index = {"source": name, "built": int(time.time()), "games": games}
    with open(index_path + ".tmp", "w") as f:
        json.dump(index, f, separators=(",", ":"))
    os.replace(index_path + ".tmp", index_path)
    os.remove(tmp_path)
    log(f"ProtonDB: index built, {len(index['games'])} games")
    return index


def summary(appid):
    try:
        with get(SUMMARY_URL.format(int(appid)), 8) as f:
            return json.load(f)
    except Exception:  # offline or unknown game: the suggestions still work
        return None


def suggest(entry, current):
    """Suggestions for one game; 'on' preselects the options a quarter or more of the players used."""
    if not entry:
        return {"n": 0, "opts": [], "proton": []}
    env, args = parse(current)
    have = set(env + args)
    keys = {t.split("=", 1)[0] for t in env}
    opts = []
    for tok, c in entry["opts"]:
        present = tok in have
        clash = ENV_RE.match(tok) and not present and tok.split("=", 1)[0] in keys
        opts.append({"tok": tok, "count": c, "present": present, "clash": bool(clash),
                     "on": not present and not clash and c * 4 >= entry["n"]})
    return {"n": entry["n"], "opts": opts, "proton": entry["proton"]}


def merge(current, toks):
    """Add env vars in front of %command% and game arguments after it; existing options win."""
    cur = (current or "").strip()
    env, args = parse(cur)
    keys = {t.split("=", 1)[0] for t in env}
    new_env = [t for t in toks if ENV_RE.match(t) and t.split("=", 1)[0] not in keys]
    new_args = [t for t in toks if not ENV_RE.match(t) and t not in args]
    if not new_env and not new_args:
        return cur
    if "%command%" not in cur:  # plain arguments (or nothing): make the command explicit
        cur = (cur + " %command%").strip() if not cur.startswith("-") and cur else ("%command% " + cur).strip()
    before, after = cur.split("%command%", 1)
    before = " ".join(k + "=" + shlex.quote(v) for k, v in (t.split("=", 1) for t in new_env)) + (" " if new_env and before.strip() else "") + before.strip()
    after = (after.strip() + " " + " ".join(shlex.quote(t) for t in new_args)).strip()
    return f"{before} %command% {after}".strip().replace("  ", " ")
