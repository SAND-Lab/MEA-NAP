"""Test that the folder picker's sidebar lists external drives.

Run from the repo root::

    uv run python python/test_gui_drives.py

  A. which mounts count as drives, on mount lists as Linux, macOS and Windows
     report them (pure strings, so every OS's rules are checked everywhere);
  B. on the machine running the test: the drives it really has mounted, and
     the sidebar of the simple view's own folder picker;
  C. a drive plugged in (or pulled out) while the picker is open.

Set ``MEANAP_EXPECT_DRIVE`` to a mounted drive's root folder to require that
it is found; the drive-sidebar workflow mounts one on every OS and sets it.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from PyQt6.QtCore import QEventLoop, QStorageInfo, QTimer, QUrl  # noqa: E402
from PyQt6.QtWidgets import QApplication, QFileDialog  # noqa: E402

from meanap.gui import drives  # noqa: E402
from meanap.gui.drives import is_user_volume, show_drives, user_volumes  # noqa: E402

FAILURES: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f"  ({detail})" if detail and not ok else ""))
    if not ok:
        FAILURES.append(name)


# ── A. Which mounts are drives ───────────────────────────────────────────────
#
# (root, file system, expected). The Linux list is this lab machine's
# QStorageInfo output; macOS and Windows are what those systems report.

print("A. Which mounts count as drives")

CASES = {
    "linux": [
        ("/", "ext4", False),
        ("/boot/efi", "vfat", False),
        ("/run", "tmpfs", False),
        ("/run/user/1000", "tmpfs", False),
        ("/snap/core22/2955", "squashfs", False),
        ("/media/alice/X9Pro1", "exfat", True),        # USB, Ubuntu/Debian
        ("/run/media/alice/USB", "vfat", True),        # USB, Fedora/Arch
        ("/mnt/ogma", "cifs", True),                    # lab share
        ("/mnt/data", "ext4", True),                    # second disk
        ("/data/lab", "nfs4", True),                    # share mounted elsewhere
        ("/run/user/1000/gvfs", "fuse.gvfsd-fuse", False),
        ("/var/lib/docker/overlay2/x/merged", "overlay", False),
        ("/proc", "proc", False),
    ],
    "darwin": [
        ("/", "apfs", False),
        ("/System/Volumes/Data", "apfs", False),
        ("/System/Volumes/VM", "apfs", False),
        ("/dev", "devfs", False),
        ("/System/Volumes/Data/home", "autofs", False),
        ("/Volumes/Untitled", "msdos", True),           # USB stick
        ("/Volumes/X9Pro1", "exfat", True),
        ("/Volumes/lab-share", "smbfs", True),         # Finder-mounted share
        ("/Volumes", "apfs", False),
    ],
    "win32": [
        ("C:/", "NTFS", True),
        ("D:/", "NTFS", True),
        ("E:/", "exFAT", True),                         # USB
        ("Z:/", "NTFS", True),                          # mapped network drive
        ("E:\\", "FAT32", True),
        ("C:/mount/folder/", "NTFS", False),            # folder mount point
    ],
}
for platform, cases in CASES.items():
    for root, fs, want in cases:
        got = is_user_volume(root, fs, platform)
        check(f"[{platform}] {root} ({fs}) → {'drive' if want else 'not a drive'}",
              got == want, f"got {got}")


# ── B. This machine ──────────────────────────────────────────────────────────

app = QApplication.instance() or QApplication(sys.argv)

print(f"\nB. This machine ({sys.platform})")
mounts = [(v.rootPath(), bytes(v.fileSystemType()).decode(errors="replace"))
          for v in QStorageInfo.mountedVolumes() if v.isValid() and v.isReady()]
found = user_volumes()
print("  mounted:", ", ".join(f"{r} [{fs}]" for r, fs in mounts))
print("  drives: ", ", ".join(found) or "(none)")


def norm(path: str) -> str:
    return path.replace("\\", "/").rstrip("/").lower() if sys.platform == "win32" \
        else path.rstrip("/")


expect = os.environ.get("MEANAP_EXPECT_DRIVE")
if expect:
    check(f"the mounted drive {expect} is found",
          norm(expect) in {norm(r) for r in found}, f"found {found}")
if sys.platform == "win32":
    check("the system drive is listed", any(norm(r) == "c:" for r in found), str(found))
else:
    check("the root file system is not listed again", "/" not in found, str(found))
    check("no system mounts are listed",
          not any(r.startswith(("/snap", "/System", "/boot", "/proc", "/sys"))
                  for r in found), str(found))

dialog = QFileDialog(None, "Select folder", str(Path.home()))
dialog.setOption(QFileDialog.Option.DontUseNativeDialog, True)
base = [u.toLocalFile() or u.toString() for u in dialog.sidebarUrls()]
timer = show_drives(dialog, interval_ms=50)
side = [u.toLocalFile() for u in dialog.sidebarUrls()]
check("the sidebar keeps Computer and home first",
      [u.toLocalFile() or u.toString() for u in dialog.sidebarUrls()][:len(base)] == base,
      str(side))
check("the sidebar lists every drive",
      {norm(p) for p in side} >= {norm(r) for r in found}, f"{side} vs {found}")


# ── C. Plugged in while the picker is open ───────────────────────────────────

print("\nC. A drive plugged in or pulled out while the picker is open")

fake_root = str(Path.home() / "fake-usb-drive")
real = drives.user_volumes
state = {"extra": []}
drives.user_volumes = lambda: sorted(real() + state["extra"])
try:
    dialog.show()

    def wait(ms: int = 300) -> None:
        # Not app.quit(): in Qt 6 that closes every window, the picker too.
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()

    def listed() -> bool:
        return QUrl.fromLocalFile(fake_root) in dialog.sidebarUrls()

    state["extra"] = [fake_root]
    wait()
    check("a drive plugged in appears", listed(),
          str([u.toString() for u in dialog.sidebarUrls()]))
    state["extra"] = []
    wait()
    check("a drive pulled out disappears", not listed(),
          str([u.toString() for u in dialog.sidebarUrls()]))

    dialog.hide()
    state["extra"] = [fake_root]
    wait()
    check("no checking once the picker is closed", not listed())
finally:
    drives.user_volumes = real
    dialog.deleteLater()

print()
if FAILURES:
    print(f"{len(FAILURES)} FAILED:")
    for f in FAILURES:
        print(f"  - {f}")
    raise SystemExit(1)
print("All drive checks passed.")
