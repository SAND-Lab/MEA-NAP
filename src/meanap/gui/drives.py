"""External drives in the sidebar of Qt's own file dialog.

Some pickers use Qt's own dialog rather than the system one, so that they can
list recordings beside the folders. Qt's sidebar only holds "Computer" and the
home folder, so a plugged-in USB drive or a mounted network share does not
appear there. You can still reach it, but only by knowing where it was mounted
(``/media/<user>/<label>``, ``/Volumes/<label>``…). :func:`show_drives` puts
those drives in the sidebar and keeps the list current while the dialog is
open, so a drive plugged in after the dialog opened shows up too.

:func:`is_user_volume` decides which mounts count. It works on plain strings
so that it can be tested without Qt and for every operating system.
"""

from __future__ import annotations

import sys

from PyQt6.QtCore import QStorageInfo, QTimer, QUrl
from PyQt6.QtWidgets import QFileDialog

#: Mounts the system makes for itself: never data.
_PSEUDO_FS = {
    "autofs", "binfmt_misc", "bpf", "cgroup", "cgroup2", "configfs", "debugfs",
    "devpts", "devtmpfs", "efivarfs", "fusectl", "hugetlbfs", "mqueue",
    "nsfs", "overlay", "proc", "pstore", "ramfs", "rpc_pipefs", "securityfs",
    "squashfs", "sysfs", "tmpfs", "tracefs", "devfs", "nullfs",
}

#: Network file systems, which may be mounted anywhere (``/mnt/share``,
#: ``/data``…) and still be where a lab keeps its recordings.
_NETWORK_FS = {
    "cifs", "smb", "smb2", "smb3", "smbfs", "nfs", "nfs4", "afpfs", "webdav",
    "davfs", "fuse.sshfs", "fuse.rclone", "fuse.gvfsd-fuse",
}

#: Linux folders under which desktops and users mount removable drives.
_LINUX_MOUNT_DIRS = ("/media/", "/run/media/", "/mnt/")

#: Linux system folders, never offered even when a network file system is
#: mounted there.
_LINUX_SYSTEM_DIRS = ("/boot", "/dev", "/proc", "/run", "/snap", "/sys",
                      "/tmp", "/var", "/usr", "/etc")


def is_user_volume(root: str, fs_type: str, platform: str = sys.platform) -> bool:
    """Whether the mount at *root* is a drive the user would look for data on.

    *fs_type* is the file system name as the OS reports it, such as ``exfat``
    or ``cifs``. *platform* is a ``sys.platform`` value.

    * **Windows**: every drive letter. The system drive is included as well,
      because data drives such as ``D:`` are often internal.
    * **macOS**: what is under ``/Volumes``. The startup disk is "Computer"
      already, and ``/System/Volumes/*`` are parts of it. Qt does not report
      volumes hidden from Finder (``MNT_DONTBROWSE``) at all, which leaves
      those out as well.
    * **Linux**: what is under ``/media``, ``/run/media`` or ``/mnt``, plus
      network shares mounted elsewhere outside the system folders. ``/`` is
      "Computer" already.
    """
    fs = fs_type.lower()
    if fs in _PSEUDO_FS:
        return False
    root = root.replace("\\", "/")
    if platform.startswith("win"):
        return len(root) <= 3 and root[1:2] == ":"
    if platform == "darwin":
        return root.startswith("/Volumes/") and root.rstrip("/") != "/Volumes"
    path = root.rstrip("/") + "/"
    if path.startswith(_LINUX_MOUNT_DIRS):
        return True
    if fs in _NETWORK_FS:
        return path != "/" and not any(
            path == d + "/" or path.startswith(d + "/") for d in _LINUX_SYSTEM_DIRS)
    return False


def user_volumes() -> list[str]:
    """The root folders of the mounted drives :func:`is_user_volume` accepts.

    Sorted, so that comparing two calls tells whether a drive came or went.
    """
    roots = []
    for vol in QStorageInfo.mountedVolumes():
        if not (vol.isValid() and vol.isReady()):
            continue
        fs = bytes(vol.fileSystemType()).decode(errors="replace")
        if is_user_volume(vol.rootPath(), fs):
            roots.append(vol.rootPath())
    return sorted(set(roots))


def show_drives(dialog: QFileDialog, interval_ms: int = 2000) -> QTimer:
    """Add the mounted drives to *dialog*'s sidebar and keep them current.

    Only has an effect on Qt's own dialog (``DontUseNativeDialog``); the
    system dialogs have their own sidebar. The sidebar keeps the entries it
    started with (Computer, home) first. The check runs every *interval_ms*
    while the dialog is open, and the timer is parented to the dialog, so it
    stops when the dialog is deleted. The timer is returned for tests.
    """
    base = list(dialog.sidebarUrls())
    shown: list[str] = []

    def refresh(initial: bool = False) -> None:
        nonlocal shown
        if not (initial or dialog.isVisible()):
            return
        roots = user_volumes()
        if roots == shown:
            return
        shown = roots
        dialog.setSidebarUrls(base + [QUrl.fromLocalFile(r) for r in roots])

    refresh(initial=True)
    timer = QTimer(dialog)
    timer.setInterval(interval_ms)
    timer.timeout.connect(refresh)
    timer.start()
    return timer
