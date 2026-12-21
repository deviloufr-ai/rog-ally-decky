"""Self-test for protondb.py: python3 test_protondb.py"""
import io
import json

import protondb as P

# parse: leading env only, wrappers dropped, args after %command%
assert P.parse("gamemoderun %command%") == ([], [])
assert P.parse("PROTON_USE_WINED3D=1 mangohud FOO=2 %command% -dx11 junk") == (["PROTON_USE_WINED3D=1"], ["-dx11"])
assert P.parse("-vulkan -skipintro") == ([], ["-vulkan", "-skipintro"])
assert P.parse('WINEDLLOVERRIDES="dinput8=n,b" %command%') == (["WINEDLLOVERRIDES=dinput8=n,b"], [])
assert P.parse('broken "quote %command%') == ([], [])  # shlex error falls back to split

# merge keeps existing wrappers and values, puts env first and args last
assert P.merge("~/fgmod/fgmod %command%", ["PROTON_ENABLE_WAYLAND=1", "-dx11"]) == \
    "PROTON_ENABLE_WAYLAND=1 ~/fgmod/fgmod %command% -dx11"
assert P.merge("", ["SteamDeck=1"]) == "SteamDeck=1 %command%"
assert P.merge("", ["-dx11"]) == "%command% -dx11"
assert P.merge("-vulkan", ["-dx11"]) == "%command% -vulkan -dx11"
assert P.merge("VKD3D_FEATURE_LEVEL=12_1 %command%", ["VKD3D_FEATURE_LEVEL=12_0"]) == "VKD3D_FEATURE_LEVEL=12_1 %command%"
assert P.merge("x %command% -dx11", ["-dx11"]) == "x %command% -dx11"
assert P.merge("", ["WINEDLLOVERRIDES=dinput8=n,b;winmm=n"]) == "WINEDLLOVERRIDES='dinput8=n,b;winmm=n' %command%"
assert P.parse(P.merge("", ["WINEDLLOVERRIDES=dinput8=n,b;winmm=n"]))[0] == ["WINEDLLOVERRIDES=dinput8=n,b;winmm=n"]


def rep(app, opts, gpu="AMD Radeon 780M", verdict="yes", variant="official", ts=2_000_000_000, **kw):
    return {"app": {"steam": {"appId": app}}, "timestamp": ts, "systemInfo": {"gpu": gpu},
            "responses": {"verdict": verdict, "launchOptions": opts, "variant": variant, **kw}}


reports = [
    rep("10", "gamemoderun SteamDeck=1 %command%"),  # env after a wrapper: ignored
    rep("10", "SteamDeck=1 PROTON_LOG=1 %command% -dx11"),
    rep("10", "SteamDeck=1 %command% -dx11", variant="ge", customProtonVersion="GE-Proton10-34"),
    rep("10", "SteamDeck=1 %command%", variant="ge", customProtonVersion="GE-Proton10-34"),
    rep("10", "-dx11", gpu="NVIDIA GeForce RTX 3080"),  # not AMD
    rep("10", "-vulkan", verdict="no"),  # not working
    rep("10", "SteamDeck=1 -old", ts=100, variant="older", protonVersion="5.0-10"),  # too old: ignored
    rep("x", "-dx11"),  # bad appid
]
text = io.StringIO(json.dumps(reports, indent=1))
idx = P.build_index(P.iter_reports(text), now=2_000_000_000)
g = idx["10"]
assert g["n"] == 4, g
assert g["opts"] == [["SteamDeck=1", 3], ["-dx11", 2]], g  # PROTON_LOG dropped, singletons dropped
assert sorted(g["proton"]) == [["GE-Proton10-34", 2], ["Proton (défaut)", 2]], g
assert "x" not in idx

# iter_reports across buffer refills
big = [rep(str(i), "-dx11 " + "a" * 5000) for i in range(400)]
assert sum(1 for _ in P.iter_reports(io.StringIO(json.dumps(big)))) == 400

s = P.suggest(g, "SteamDeck=0 %command% -dx11")
by = {o["tok"]: o for o in s["opts"]}
assert by["SteamDeck=1"]["clash"] and not by["SteamDeck=1"]["on"]
assert by["-dx11"]["present"] and not by["-dx11"]["on"]
s = P.suggest(g, "")
assert [o["on"] for o in s["opts"]] == [True, True]
assert P.suggest(None, "") == {"n": 0, "opts": [], "proton": []}
print("OK protondb")
