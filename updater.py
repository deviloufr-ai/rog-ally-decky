"""Self-update from this plugin's GitHub releases (zip + sha256 built by CI on each tag)."""
import hashlib
import io
import json
import os
import shutil
import tempfile
import zipfile

import protondb

REPO = "deviloufr-ai/rog-ally-decky"
API = f"https://api.github.com/repos/{REPO}/releases/latest"
ZIP = "rog-ally.zip"
TOP = "rog-ally/"  # every file in the zip sits under this folder


def vtuple(v):
    """'v0.7.1' -> (0, 7, 1); anything unparsable sorts first."""
    try:
        return tuple(int(x) for x in str(v).lstrip("v").split("."))
    except ValueError:
        return ()


def latest(timeout=15):
    """(version, zip_url, sha_url) of the newest release, or None when it has no usable assets."""
    with protondb.get(API, timeout) as r:
        rel = json.load(r)
    assets = {a["name"]: a["browser_download_url"] for a in rel.get("assets", [])}
    if ZIP not in assets or ZIP + ".sha256" not in assets:
        return None
    return rel["tag_name"].lstrip("v"), assets[ZIP], assets[ZIP + ".sha256"]


def check_zip(data, sha_text):
    """Verified, safe member list of a release zip; raises ValueError otherwise."""
    want = sha_text.split()[0].strip().lower() if sha_text.split() else ""
    if hashlib.sha256(data).hexdigest() != want:
        raise ValueError("empreinte SHA-256 incorrecte")
    z = zipfile.ZipFile(io.BytesIO(data))
    names = z.namelist()
    for n in names:  # no absolute paths, no "..": the zip may only write inside the plugin folder
        if not n.startswith(TOP) or ".." in n.split("/") or n.startswith("/"):
            raise ValueError(f"chemin refusé dans l'archive : {n}")
    if TOP + "plugin.json" not in names or TOP + "main.py" not in names:
        raise ValueError("archive incomplète")
    return z


def install(data, sha_text, plugin_dir):
    """Replace plugin_dir's files with the zip's; returns the installed version."""
    z = check_zip(data, sha_text)
    tmp = tempfile.mkdtemp(prefix="rog-ally-update-")
    try:
        z.extractall(tmp)
        src = os.path.join(tmp, TOP.rstrip("/"))
        with open(os.path.join(src, "plugin.json")) as f:
            version = json.load(f)["version"]
        shutil.copytree(src, plugin_dir, dirs_exist_ok=True)
        return version
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def download(url, timeout=60):
    with protondb.get(url, timeout) as r:
        return r.read()
