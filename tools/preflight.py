"""Checks made before a disc image is patched: is it a kind of file wit can read, and is there room for the work?

Both raise RuntimeError with a message fit for the user.  A check that cannot be made (a drive that does not report
its free space, say) never stops the patch.  The same file is used by all of the Wii-Patches disc patchers.
"""

import os
import shutil
import struct

GB = 1 << 30
MARGIN = GB // 2  # small files round up to whole clusters, and nobody wants a drive filled to the last byte
WII_MAGIC = 0x5D1C9EA3  # at 0x18 of a plain disc image
DVD5, DVD9 = 4699979776, 8511160320  # a plain .iso is always a whole disc, single or double layer

NOT_DISCS = (  # what files dropped by mistake start with
    (b"MZ", "This file is a Windows program, not a disc image."),
    (b"PK\x03\x04", "This file is a .zip archive, not a disc image. Unpack it first."),
    (b"7z\xbc\xaf\x27\x1c", "This file is a .7z archive, not a disc image. Unpack it first."),
    (b"Rar!\x1a\x07", "This file is a .rar archive, not a disc image. Unpack it first."),
)


def check_type(image):
    """Refuse files wit cannot read, by their first bytes rather than by their name."""
    try:
        with open(image, "rb") as f:
            head = f.read(0x20)
    except OSError:
        return
    if len(head) == 0x20 and struct.unpack_from(">I", head, 0x18)[0] == WII_MAGIC:
        return
    if head[:4] == b"RVZ\x01":
        raise RuntimeError(
            "This disc image is an .rvz file, which this patcher cannot read. Convert it to .iso first.\n\n"
            "In Dolphin, right-click the game in the list and choose Convert File..., set Format to ISO and "
            "press Convert... Then patch the .iso it makes."
        )
    for magic, text in NOT_DISCS:
        if head.startswith(magic):
            raise RuntimeError(text + "\n\nChoose the game's .wbfs or .iso file.")


def file_size(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


def unpacked_size(image):
    """Space the extracted disc takes, as far as the image tells: a .wbfs holds just the used part of the disc.
    A plain .iso is as big for a tiny game as for a full one, so there the size is only known after extracting: it
    is left out rather than guessed, and the second check_space sees what is really left."""
    return file_size(image) if image.lower().endswith(".wbfs") else 0


def rebuilt_size(image, out=None):
    """Space the rebuilt image takes at most, in the format its name asks for."""
    size = file_size(image)
    if (out or image).lower().endswith(".iso") and not image.lower().endswith(".iso"):
        return DVD5 if size <= DVD5 else DVD9
    return size


def tree_size(folder):
    return sum(file_size(os.path.join(r, name)) for r, _, files in os.walk(folder) for name in files)


def same_drive(a, b):
    try:
        return os.stat(a).st_dev == os.stat(b).st_dev
    except OSError:
        return True


def _drive(folder):
    """What to call the place: a drive letter on Windows, the folder elsewhere."""
    folder = os.path.abspath(folder)
    return "drive " + os.path.splitdrive(folder)[0] if os.name == "nt" else folder


def require(*needs, used=(None, 0), how="about"):
    """`needs`: (folder, bytes) pairs that must all fit at the same time; folders on one drive are added up.
    `used`: what work files already take in a folder.  They are gone by the time the user reads the message, so it
    counts them as needed and as free."""
    drives = {}
    for folder, size in needs:
        if size <= 0:
            continue
        try:
            drives.setdefault(os.stat(folder).st_dev, [folder, 0])[1] += size
        except OSError:
            pass
    for folder, size in drives.values():
        try:
            free = shutil.disk_usage(folder).free
        except OSError:
            continue
        size += MARGIN
        if free < size:
            if used[0] and same_drive(folder, used[0]):
                size, free = size + used[1], free + used[1]
            raise RuntimeError(
                "Not enough free space on %s.\n\n"
                "Patching this disc needs %s %.1f GB free there, and %.1f GB is free. Your disc image has not been "
                "changed. Free up some space there, then try again."
                % (_drive(folder), how, -(-size * 10 // GB) / 10, free * 10 // GB / 10)
            )


def check_space(image, work, fst=None, out=None, backup="copy", staged=True):
    """Room for patching `image`: it is extracted into `work`, rebuilt there (or, not `staged`, straight to its final
    place) and put in place of the original, which is kept as <name>.bak by a "copy" or a "rename".  With `out` the
    result goes there instead and the original stays as it is.
    Call it before extracting, and again before rebuilding with the extracted tree `fst`, whose size is then known."""
    size, result = file_size(image), rebuilt_size(image, out)
    work = os.path.dirname(os.path.abspath(work))  # the temporary folder's own name means nothing to the user
    folder = os.path.dirname(os.path.abspath(out or image))
    keep = not out and not os.path.exists(image + ".bak")
    needs = [(work if staged else folder, result)]
    if not fst:
        needs.append((work, unpacked_size(image)))
    used = (work, tree_size(fst) if fst else 0)
    if keep and backup == "copy":
        needs.append((folder, size))
    if staged and not same_drive(work, folder) and (out or (keep and backup == "rename")):
        needs.append((folder, result))  # moving it to another drive makes a second copy
    require(*needs, used=used, how="about" if fst or unpacked_size(image) else "at least")
