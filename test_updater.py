"""Self-test of updater.py. Run: python3 test_updater.py"""
import hashlib
import io
import json
import os
import sys
import tempfile
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import updater  # noqa: E402


def make_zip(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, text in files.items():
            z.writestr(name, text)
    data = buf.getvalue()
    return data, hashlib.sha256(data).hexdigest() + "  rog-ally.zip\n"


assert updater.vtuple("v0.10.0") > updater.vtuple("0.9.9") > updater.vtuple("0.7.1") > updater.vtuple("garbage")

good = {"rog-ally/plugin.json": json.dumps({"version": "0.8.0"}), "rog-ally/main.py": "# new", "rog-ally/dist/index.js": "//"}
data, sha = make_zip(good)
d = tempfile.mkdtemp()
with open(os.path.join(d, "main.py"), "w") as f:
    f.write("# old")
with open(os.path.join(d, "keep.txt"), "w") as f:
    f.write("x")
assert updater.install(data, sha, d) == "0.8.0"
assert open(os.path.join(d, "main.py")).read() == "# new" and os.path.exists(os.path.join(d, "dist", "index.js"))
assert os.path.exists(os.path.join(d, "keep.txt"))  # files the release doesn't ship are left alone


def refused(files, sha=None):
    data, good_sha = make_zip(files)
    try:
        updater.check_zip(data, sha or good_sha)
    except ValueError:
        return True
    return False


assert refused(good, sha="0" * 64 + "  rog-ally.zip")  # tampered or truncated download
assert refused({**good, "rog-ally/../../etc/evil": "x"})  # path escaping the plugin folder
assert refused({**good, "other/main.py": "x"})  # outside the expected top folder
assert refused({"rog-ally/main.py": "x"})  # no plugin.json
print("OK updater")
