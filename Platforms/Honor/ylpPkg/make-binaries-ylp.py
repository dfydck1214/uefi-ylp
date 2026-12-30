#!/usr/bin/env python3
"""Build the local Binaries/ylp tree for the Honor YLP-W00 (MagicPad 3 Pro 13.3) UEFI build.

The HONOR stock UEFI partition (`uefi_a` / `uefi_b`, ELF64 with one FV) holds the vendor
DXE drivers that ylpPkg's Include/*.inc reference as `Binaries/ylp/QcomPkg/Drivers/<name>/<name>.inf`.
For each referenced module this script extracts:

    QcomPkg/Drivers/<name>/<name>.efi      PE32 section bytes (stock, unmodified)
    QcomPkg/Drivers/<name>/<name>.depex    DXE_DEPEX section bytes from the FFS file
    QcomPkg/Drivers/<name>/<name>.inf      generated: FILE_GUID = the stock FFS file GUID
    QcomPkg/Drivers/<name>/<name>.inf      MODULE_TYPE = DXE_DRIVER, [Binaries.AARCH64] PE32+DXE_DEPEX
    manifest.json                          sizes, SHA-256, GUIDs (keep local, not for commit)

The blob set is proprietary vendor firmware: keep it outside version control. Only this
generator is committed. Porting the Mu-Silicium behaviour patches (ButtonsDxe power key,
PmicDxe/SPMI, TzDxeLA, UsbConfigDxe, UsbMsdDxe, UFSDxe) onto these stock images is a later
step; the historical Lenovo-Y700 patch sites are kept in wuji-make-binaries-legacy.py.

Usage (from the device repo root):
  python3 firmware/mu-silicium/make-binaries-ylp.py \\
      --uefi /path/to/fw_uefi_a.img \\
      --out  /path/to/uefi-ylp/Binaries/ylp \\
      [--include-dir firmware/mu-silicium/ylpPkg/Include] \\
      [--raw-dir /path/to/RawFiles]

Needs `pip install uefi_firmware`.
"""
import argparse
import hashlib
import json
import re
import uuid
from pathlib import Path

from uefi_firmware import AutoParser

INF_TMPL = """[Defines]
  INF_VERSION                    = 0x0001001B
  BASE_NAME                      = "{name}"
  FILE_GUID                      = {guid}
  MODULE_TYPE                    = DXE_DRIVER
  VERSION_STRING                 = 1.0
  ENTRY_POINT                    = EfiEntry

[Binaries.AARCH64]
  DXE_DEPEX|{name}.depex|*
  PE32|{name}.efi|*

[Depex]
  TRUE
"""


def needed_from_includes(inc_dir: Path):
    names = set()
    for inc in sorted(inc_dir.glob("*.inc")):
        if inc.name.endswith(".bak-full"):
            continue
        for m in re.finditer(r"Binaries/ylp/QcomPkg/Drivers/([^/\s]+)/\1\.inf", inc.read_text(errors="ignore")):
            names.add(m.group(1))
    return names


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--uefi", required=True, help="stock uefi_a/uefi_b image (ELF64 with one FV)")
    ap.add_argument("--out", required=True, help="destination, e.g. <uefi checkout>/Binaries/ylp")
    ap.add_argument("--include-dir", default=str(Path(__file__).resolve().parent / "ylpPkg" / "Include"))
    ap.add_argument("--raw-dir", default=None, help="directory with RawFiles (SecParti.cfg, panel XMLs)")
    a = ap.parse_args()

    out = Path(a.out)
    data = Path(a.uefi).read_bytes()
    idx = data.find(b"_FVH") - 0x28
    if idx < 0:
        raise SystemExit("no _FVH in image")
    res = AutoParser(data[idx:], None).parse()

    files = []

    def walk(o):
        if type(o).__name__ == "FirmwareFile":
            files.append(o)
        for c in (getattr(o, "objects", None) or []):
            walk(c)

    walk(res)

    want = needed_from_includes(Path(a.include_dir))
    found = {}
    for f in files:
        secs = getattr(f, "objects", None) or []
        ui = None
        pe = None
        depex = None
        for s in secs:
            nm = getattr(s, "name", None)
            if nm and not nm.endswith(".efi") and nm != "InfSection" and ui is None:
                ui = nm
            t = getattr(s, "type", None)
            if t == 16:
                pe = s
            elif t == 19:
                depex = s
        if ui and pe is not None and ui in want:
            found[ui] = (f, pe.data, getattr(depex, "data", None) if depex else None)

    missing = sorted(want - set(found))
    if missing:
        print("missing modules in image:", ", ".join(missing))

    manifest = []
    drivers = out / "QcomPkg" / "Drivers"
    drivers.mkdir(parents=True, exist_ok=True)
    for name in sorted(found):
        f, blob, dep = found[name]
        if blob[0:2] != b"MZ":
            continue
        d = drivers / name
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{name}.efi").write_bytes(blob)
        g = getattr(f, "guid", b"")
        gs = str(uuid.UUID(bytes_le=bytes(g))).upper() if g and len(g) == 16 else "00000000-0000-0000-0000-000000000000"
        dep_bytes = dep or b"\x03"
        (d / f"{name}.depex").write_bytes(dep_bytes)
        (d / f"{name}.inf").write_text(INF_TMPL.format(name=name, guid=gs))
        manifest.append({
            "module": name, "bytes": len(blob), "sha256": hashlib.sha256(blob).hexdigest(),
            "guid": gs, "depex_sha256": hashlib.sha256(dep_bytes).hexdigest(),
            "depex_len": len(dep_bytes),
        })

    if a.raw_dir:
        rd = Path(a.raw_dir)
        if rd.is_dir():
            dst = out / "RawFiles"
            dst.mkdir(parents=True, exist_ok=True)
            for p in rd.iterdir():
                if p.is_file():
                    (dst / p.name).write_bytes(p.read_bytes())

    (out / "manifest.json").write_text(json.dumps(manifest, indent=1))
    print(f"{len(manifest)} modules -> {out}")
    for m in manifest:
        print(f"  {m['module']:26s} {m['bytes']:7d} efi {m['sha256'][:12]} depex {m['depex_len']:3d} {m['depex_sha256'][:12]}")


if __name__ == "__main__":
    main()
