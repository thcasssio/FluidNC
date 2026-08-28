#!/usr/bin/env python3
"""Write the manifest.json that the FluidNC WebInstaller reads for this fork.

Format reference (both consulted, not guessed):

  * breiler/fluid-installer, src/services/GitHubService.ts -- the types the
    installer actually parses: GithubReleaseManifest {name, version, images,
    files?, installable}, FirmwareImage {size, offset, path, signature},
    FirmwareFile {size, controller-path, path, signature} and the recursive
    FirmwareChoice {name, description, choice-name, images?, erase?, choices}.
  * bdring/fluidnc-releases, releases/v4.0.5-pre3/manifest.json -- a real
    manifest produced by upstream's build-release.py, which is where the image
    key names ("esp32-bootloader", "esp32-wifi-4m-filesystem", ...) and the
    exact wording of the installation choices come from.

Two things worth knowing about the format:

  * getImageFiles() fetches `manifestBaseUrl + "/" + image.path`, so every path
    is relative to the directory the manifest itself is served from. Upstream
    serves a directory tree and uses paths like "esp32/wifi/firmware.bin";
    a GitHub release is a flat namespace, so the default here is a bare file
    name. --path-prefix covers the tree layout if these files are ever mirrored
    into a releases repository.
  * The image keys are just labels that "installable" refers to. They are kept
    identical to upstream's so anything that recognises upstream manifests
    recognises this one too.

No offset is hardcoded in this script. The workflow reads all five out of the
FluidNC source tree being built (platformio.ini -> the partition CSV, plus the
official install_scripts) and passes them in; a wrong offset should come from a
changed source tree, never from a stale constant in here.
"""

import argparse
import hashlib
import json
import os
import sys

# Image key -> (file name in --dir, name of the offset argument).
# Keys match bdring/fluidnc-releases; "4m" is the flash size, "wifi" the
# PlatformIO env, exactly as upstream names them.
IMAGES = [
    ("esp32-bootloader", "bootloader.bin", "bootloader_offset"),
    ("esp32-4m-partitions", "partitions.bin", "partitions_offset"),
    ("esp32-bootapp", "boot_app0.bin", "bootapp_offset"),
    ("esp32-wifi-firmware", "firmware.bin", "firmware_offset"),
    ("esp32-wifi-4m-filesystem", "littlefs.bin", "filesystem_offset"),
]

# Verbatim from upstream's build-release.py, so the installer shows this build
# with the same wording as an official one.
FRESH_INSTALL = {
    "name": "fresh-install",
    "description": "Complete FluidNC installation, erasing all previous data",
}
FIRMWARE_UPDATE = {
    "name": "firmware-update",
    "description": "Update FluidNC to latest firmware version, preserving previous filesystem data.",
}
FILESYSTEM_UPDATE = {
    "name": "filesystem-update",
    "description": "Update FluidNC filesystem only, erasing previous filesystem data.",
}

BOARD_NAME = "dlc32-ts35"
BOARD_DESCRIPTION = "MKS DLC32 V2.1 (ESP32-WROOM, 4 MB) with an MKS TS35-R touchscreen"


def digest(path):
    """(size, SHA2-256 hex) of a file, read in chunks -- littlefs.bin is small
    today but nothing here should assume that."""
    h = hashlib.sha256()
    size = 0
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
            size += len(chunk)
    return size, h.hexdigest()


def normalize_offset(value, what):
    """Offsets travel through the manifest as strings ("0x10000"), which is how
    upstream writes them and how the installer passes them to esptool. Parsed
    here only to reject something that is not an address at all."""
    text = value.strip().lower()
    try:
        int(text, 16)
    except ValueError:
        sys.exit("error: %s offset %r is not a hex address" % (what, value))
    if not text.startswith("0x"):
        sys.exit("error: %s offset %r must be written as 0x..." % (what, value))
    return text


def rel_path(prefix, filename):
    return "%s/%s" % (prefix.strip("/"), filename) if prefix.strip("/") else filename


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dir", required=True,
                    help="directory holding the built images")
    ap.add_argument("--output", default=None,
                    help="where to write the manifest (default: <dir>/manifest.json)")
    ap.add_argument("--version", required=True,
                    help="version string for the manifest; the release tag")
    ap.add_argument("--name", default="FluidNC (DLC32 + TS35)")
    ap.add_argument("--upstream-version", default=None,
                    help="the bdring/FluidNC tag this was built from")
    ap.add_argument("--source-url", default=None)
    ap.add_argument("--release-url", default=None)
    ap.add_argument("--path-prefix", default="",
                    help="directory prefix for image paths, relative to the "
                         "manifest (default: none, i.e. flat release assets)")
    ap.add_argument("--webui", default=None,
                    help="optional gzipped WebUI page in --dir, published as an "
                         "uploadable file as well as inside littlefs.bin")
    for _, filename, argname in IMAGES:
        ap.add_argument("--" + argname.replace("_", "-"), required=True,
                        metavar="0x...", help="flash offset of " + filename)
    args = ap.parse_args()

    offsets = vars(args)
    manifest = {
        "name": args.name,
        "version": args.version,
        "images": {},
        "files": {},
        "upload": {
            "name": "upload",
            "description": "Things you can upload to the file system",
            "choice-name": "Upload group",
            "choices": [],
        },
        "installable": {
            "name": "installable",
            "description": "Things you can install",
            # Upstream offers a processor choice here because it ships several
            # MCUs. This fork ships one board, so the top level names the board
            # and the tree is one level shallower in content, same in shape.
            "choice-name": "Board",
            "choices": [],
        },
    }
    # Informational, ignored by the installer's type, but it is what tells a
    # human which upstream release a downloaded manifest came from.
    if args.upstream_version:
        manifest["upstream_version"] = args.upstream_version
    if args.source_url:
        manifest["source_url"] = args.source_url
    if args.release_url:
        manifest["release_url"] = args.release_url

    for key, filename, argname in IMAGES:
        path = os.path.join(args.dir, filename)
        if not os.path.isfile(path):
            sys.exit("error: missing image %s" % path)
        size, sha = digest(path)
        manifest["images"][key] = {
            "size": size,
            "offset": normalize_offset(offsets[argname], filename),
            "path": rel_path(args.path_prefix, filename),
            "signature": {"algorithm": "SHA2-256", "value": sha},
        }

    if args.webui:
        path = os.path.join(args.dir, args.webui)
        if not os.path.isfile(path):
            sys.exit("error: missing WebUI file %s" % path)
        size, sha = digest(path)
        manifest["files"]["WebUI-2"] = {
            "size": size,
            # Same destination upstream uses; FluidNC serves /localfs/index.html.gz.
            "controller-path": "/localfs/index.html.gz",
            "path": rel_path(args.path_prefix, args.webui),
            "signature": {"algorithm": "SHA2-256", "value": sha},
        }
        manifest["upload"]["choices"].append({
            "name": "WebUI generation 2",
            "description": "Add WebUI to local filesystem",
            "files": ["WebUI-2"],
        })
    else:
        del manifest["files"]
        del manifest["upload"]

    def installable(kind, erase, images):
        for image in images:
            if image not in manifest["images"]:
                sys.exit("error: choice %s refers to unknown image %s"
                         % (kind["name"], image))
        return {
            "name": kind["name"],
            "description": kind["description"],
            "erase": erase,
            "images": images,
        }

    manifest["installable"]["choices"].append({
        "name": BOARD_NAME,
        "description": BOARD_DESCRIPTION,
        "choice-name": "Installation type",
        "choices": [
            # Full set, in upstream's order. erase=true wipes the flash first,
            # so this one has to carry the filesystem or the board comes back
            # with no WebUI.
            installable(FRESH_INSTALL, True, [
                "esp32-4m-partitions",
                "esp32-bootloader",
                "esp32-bootapp",
                "esp32-wifi-firmware",
                "esp32-wifi-4m-filesystem",
            ]),
            installable(FIRMWARE_UPDATE, False, ["esp32-wifi-firmware"]),
            # Not offered by upstream's manifest, but the same shape as the
            # firmware update (erase=false, one image) and the only way back for
            # a board whose filesystem was wiped without reflashing firmware.
            installable(FILESYSTEM_UPDATE, False, ["esp32-wifi-4m-filesystem"]),
        ],
    })

    output = args.output or os.path.join(args.dir, "manifest.json")
    with open(output, "w") as f:
        json.dump(manifest, f, indent=2)
        f.write("\n")
    print("wrote %s (%d images)" % (output, len(manifest["images"])))


if __name__ == "__main__":
    main()
