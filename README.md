# ROG Ally (Decky plugin)

Decky Loader plugin for the ASUS ROG Ally / Ally X on Bazzite or SteamOS. It runs as root and writes the kernel's sysfs knobs directly.

Tabs in the Quick Access menu:

- **Performance**: platform profile, manual TDP, CPU (EPP, boost, SMT), GPU clocks, battery charge limit, download mode (screen and lights off, quiet profile; any button wakes it).
- **Jeu**: per-game profiles, ProtonDB launch-option suggestions from the public [bdefore/protondb-data](https://github.com/bdefore/protondb-data) dump (AMD reports from the last two years).
- **Lumière**: joystick ring effects (static, breathe, pulse, flash, rainbow, wave, battery, ambilight from the screen edges or around the sticks), rumble strength.
- **Infos**: live temperatures, fan, power draw, battery health and runtime, device info, updates.

## Install

Download `rog-ally.zip` from the latest release, check it against `rog-ally.zip.sha256`, then:

```sh
sha256sum -c rog-ally.zip.sha256
unzip rog-ally.zip
sudo cp -r rog-ally/. ~/homebrew/plugins/rog-ally/
sudo systemctl restart plugin_loader
```

## Updates

The plugin checks the latest GitHub release once a day (and on demand from the Infos tab). When a newer version exists and no game is running, it downloads the zip, verifies its SHA-256, refuses any path outside the plugin folder, installs it and restarts Decky. Turn it off with "Mise à jour automatique".

Releases are built by CI: push a tag `vX.Y.Z` that matches `plugin.json`, and the workflow runs the tests and publishes the zip and its checksum.

## Tests

```sh
python3 test_main.py && python3 test_protondb.py && python3 test_updater.py
```

`test_main.py` uses a fake sysfs tree; it needs Linux (paths contain colons).
