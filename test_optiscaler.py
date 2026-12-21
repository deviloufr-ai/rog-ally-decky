"""Self-test of optiscaler.py. Run: python3 test_optiscaler.py"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import optiscaler  # noqa: E402

with tempfile.TemporaryDirectory() as d:
    steam, lib2 = os.path.join(d, "Steam"), os.path.join(d, "SD")
    os.makedirs(os.path.join(steam, "steamapps"))
    with open(os.path.join(steam, "steamapps", "libraryfolders.vdf"), "w") as f:
        f.write(f'"libraryfolders"\n{{\n "0" {{ "path" "{steam}" }}\n "1" {{ "path" "{lib2}" }}\n}}\n')
    game = os.path.join(lib2, "steamapps", "common", "My Game", "bin")
    os.makedirs(game)
    with open(os.path.join(lib2, "steamapps", "appmanifest_42.acf"), "w") as f:
        f.write('"AppState"\n{\n "appid" "42"\n "installdir" "My Game"\n}\n')
    ini = os.path.join(game, "OptiScaler.ini")
    with open(ini, "w") as f:
        f.write("[FSRFG]\nFPTHybridSpin = auto\nFPTHybridSpinTime = auto\nFPTWaitForSingleObjectOnFence=auto\n")

    assert optiscaler.find_ini(steam, 42) == ini
    assert optiscaler.find_ini(steam, 7) is None
    assert optiscaler.pacing(ini) is False
    assert optiscaler.set_pacing(ini, True) is True
    text = open(ini).read()
    assert "FPTHybridSpin = true\n" in text and "FPTWaitForSingleObjectOnFence=true" in text
    assert "FPTHybridSpinTime = auto" in text  # neighbour key untouched
    assert optiscaler.set_pacing(ini, False) is False and "FPTHybridSpin = auto" in open(ini).read()

    with open(ini, "w") as f:
        f.write("[FrameGen]\nEnabled=true\n")  # OptiScaler 0.9.4: no pacing keys
    assert optiscaler.pacing(ini) is None

print("OK optiscaler")
