"""Load the sections masonry module on every dashboard.

The module (config/www/nivuus-sections-masonry/, an OWNED_TREES entry) is
added to Home Assistant's `frontend: extra_module_url` by a package fragment
this hook writes, config/packages/nivuus_sections_masonry.yaml. Not through
.storage/lovelace_resources: that file belongs to a running Home Assistant,
which rewrites it from memory, and a hook writing beside it loses the race.
The configuration already loads config/packages/ (the starting
configuration.yaml of this package, and every live install).

The URL carries the module's content hash. Home Assistant serves /local with
a 31-day browser cache: a changed module under an unchanged URL would never
reach a browser that holds the old one.

extra_module_url is read when Home Assistant starts, so a changed fragment
applies at its next restart; the hook says so in its report, and only then.
"""
import hashlib
import os

import safe_files

MODULE_REL = "config/www/nivuus-sections-masonry/nivuus-sections-masonry.js"
MODULE_URL = "/local/nivuus-sections-masonry/nivuus-sections-masonry.js"
FRAGMENT_REL = "config/packages/nivuus_sections_masonry.yaml"


def fragment_text(module_bytes):
    """The fragment that loads the module under its content hash."""
    version = hashlib.sha256(module_bytes).hexdigest()[:12]
    return (
        "# Laid down by home-manager at every install: do not edit, it is\n"
        "# rewritten. Loads the sections masonry module on every dashboard;\n"
        "# ?v= is the module's content hash (/local is cached 31 days).\n"
        "frontend:\n"
        "  extra_module_url:\n"
        f"    - {MODULE_URL}?v={version}\n"
    )


def sync_fragment(dest):
    """Write the fragment when it differs. Returns the report lines.

    A link or a non-file at the fragment's name stops the phase
    (safe_files.UnsafePath): it is not this package's to replace.
    """
    with open(os.path.join(dest, MODULE_REL), "rb") as fh:
        wanted = fragment_text(fh.read())
    path = os.path.join(dest, FRAGMENT_REL)
    safe_files.require_plain_dir(os.path.dirname(path))
    safe_files.require_regular_or_absent(path)
    if safe_files.read_text(path) == wanted:
        return []
    os.makedirs(os.path.dirname(path), exist_ok=True)
    safe_files.write_atomic(path, wanted, 0o644)
    return [f"{FRAGMENT_REL} written: restart Home Assistant to load the "
            "new sections masonry module"]
