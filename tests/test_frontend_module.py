#!/usr/bin/env python3
"""The sections masonry module is loaded through a package fragment.

hooks/install.py writes config/packages/nivuus_sections_masonry.yaml, which
adds the module to `frontend: extra_module_url`. The URL carries the module's
content hash: Home Assistant serves /local with a 31-day browser cache, so a
changed module under an unchanged URL would never reach a browser that has
the old one.

Run: python3 tests/test_frontend_module.py
"""
import hashlib
import json
import pathlib
import subprocess
import sys
import tempfile

import yaml

REPO = pathlib.Path(__file__).resolve().parents[1]
HOOK = REPO / "hooks" / "install.py"
DEST_REL = "opt/nivuus/home-manager"
MODULE = (REPO / "stack" / "config" / "www" / "nivuus-sections-masonry"
          / "nivuus-sections-masonry.js")
FRAGMENT_REL = "config/packages/nivuus_sections_masonry.yaml"
ANSWERS = {
    "radio_mode": "reseau", "slzb_host": "10.0.0.5", "thread_port": "6638",
    "zigbee_port": "7638", "rcp_baudrate": "460800",
    "thread_device": "/dev/ttyACM0", "zigbee_device": "/dev/ttyACM1",
    "thread_txpower": "20", "backbone_if": "br0", "timezone": "Europe/Paris",
}
RESTART_HINT = "restart Home Assistant"

failures = []


def check(label, got, want):
    if got != want:
        failures.append(f"{label}: got {got!r}, want {want!r}")


def run(root):
    return subprocess.run(
        [sys.executable, str(HOOK), "--phase", "install", "--root", str(root)],
        input=json.dumps({"answers": ANSWERS}), capture_output=True, text=True)


def prepared(root):
    dest = pathlib.Path(root) / DEST_REL
    (dest / "mosquitto").mkdir(parents=True)
    (dest / "zigbee2mqtt").mkdir(parents=True)
    (dest / "zigbee2mqtt" / "configuration.yaml").write_text("advanced:\n")
    return dest


expected_url = ("/local/nivuus-sections-masonry/nivuus-sections-masonry.js?v="
                + hashlib.sha256(MODULE.read_bytes()).hexdigest()[:12])

# A fresh install lays the fragment down, with the module's hash in the URL.
with tempfile.TemporaryDirectory() as root:
    dest = prepared(root)
    first = run(root)
    check("a fresh install succeeds", first.returncode, 0)
    fragment = dest / FRAGMENT_REL
    check("the fragment is laid down", fragment.is_file(), True)
    if fragment.is_file():
        check("the fragment loads the module under its content hash",
              yaml.safe_load(fragment.read_text()),
              {"frontend": {"extra_module_url": [expected_url]}})
    check("a new fragment asks for a Home Assistant restart",
          RESTART_HINT in first.stdout, True)

    second = run(root)
    check("a second install succeeds", second.returncode, 0)
    check("an unchanged fragment asks for nothing",
          RESTART_HINT in second.stdout, False)

# A fragment from an earlier version of the module is replaced.
with tempfile.TemporaryDirectory() as root:
    dest = prepared(root)
    fragment = dest / FRAGMENT_REL
    fragment.parent.mkdir(parents=True)
    fragment.write_text("frontend:\n  extra_module_url:\n"
                        "    - /local/nivuus-sections-masonry/"
                        "nivuus-sections-masonry.js?v=000000000000\n")
    neighbour = fragment.parent / "home_desk.yaml"
    neighbour.write_text("# another package's\n")
    proc = run(root)
    check("an update over an old fragment succeeds", proc.returncode, 0)
    check("the old fragment is replaced",
          yaml.safe_load(fragment.read_text()),
          {"frontend": {"extra_module_url": [expected_url]}})
    check("a changed fragment asks for a Home Assistant restart",
          RESTART_HINT in proc.stdout, True)
    check("another package's fragment is left alone",
          neighbour.read_text(), "# another package's\n")

# A link planted at the fragment's name is refused, never written through.
with tempfile.TemporaryDirectory() as root:
    dest = prepared(root)
    fragment = dest / FRAGMENT_REL
    fragment.parent.mkdir(parents=True)
    target = pathlib.Path(root) / "elsewhere.yaml"
    target.write_text("untouched\n")
    fragment.symlink_to(target)
    proc = run(root)
    check("a link at the fragment's name fails the phase",
          proc.returncode != 0, True)
    check("the link's target is not written", target.read_text(),
          "untouched\n")

if failures:
    print("\n".join(failures))
    sys.exit(1)
print("test_frontend_module: OK")
