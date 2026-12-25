"""The iPod as a USB device: what the kernel says about it, without touching the iPod."""
import os
from dataclasses import dataclass

SYS_BLOCK = "/sys/class/block"
SYS_USB = "/sys/bus/usb/devices"
APPLE = "05ac"

# USB product IDs of iPods that show up as a disk
PRODUCTS = {
    "1201": "ipod3g", "1202": "ipod1g2g", "1203": "ipod4g", "1204": "ipodcolor", "1205": "ipodmini1g",
    "1209": "ipodvideo", "120a": "ipodnano1g", "1260": "ipodnano2g", "1261": "ipod6g",
    "1262": "ipodnano3g", "1263": "ipodnano4g", "1265": "ipodnano5g", "1266": "ipodnano6g", "1267": "ipodnano7g",
}

# Rockbox stops answering when a read is larger than this (a bug in its USB
# mode with flash adapters), until the kernel resets it after 30 seconds.
SAFE_REQUEST_KB = 64


@dataclass
class UsbDevice:
    path: str
    product_id: str = ""
    maker: str = ""
    serial: str = ""
    speed: int = 0            # Mbit/s
    disk: str = ""            # sda
    disk_model: str = ""
    disk_size: int = 0        # bytes
    sector_size: int = 0
    request_kb: int = 0       # largest read or write the kernel sends

    @property
    def rockbox_mode(self):
        return "rockbox" in self.maker.lower()

    @property
    def may_stall(self):
        return self.rockbox_mode and self.request_kb > SAFE_REQUEST_KB


@dataclass
class Found:
    usb: UsbDevice
    partition: str
    root: str                 # mount point, "" when not mounted
    file_system: str = ""
    readonly: bool = False


def _read(*parts):
    try:
        with open(os.path.join(*parts), encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except OSError:
        return ""


def _int(text):
    try:
        return int(float(text))
    except ValueError:
        return 0


def _is_ipod(path):
    return _read(path, "idVendor") == APPLE and _read(path, "idProduct") in PRODUCTS


def usb_device(device_file):
    """The iPod behind a block device such as /dev/sda2, or None if it isn't one."""
    name = os.path.basename(os.path.realpath(device_file))
    block = os.path.realpath(os.path.join(SYS_BLOCK, name))
    if not os.path.isdir(block):
        return None
    disk = os.path.dirname(block) if os.path.exists(os.path.join(block, "partition")) else block
    path = disk
    while path not in ("/", "/sys") and not _is_ipod(path):
        path = os.path.dirname(path)
    if path in ("/", "/sys"):
        return None
    vendor, model = _read(disk, "device", "vendor"), _read(disk, "device", "model")
    return UsbDevice(
        path=path,
        product_id=_read(path, "idProduct"),
        maker=_read(path, "manufacturer"),
        serial=_read(path, "serial"),
        speed=_int(_read(path, "speed")),
        disk=os.path.basename(disk),
        # both are cut to a fixed width: "iFlash-P" + "latform iPod Ada" is one name
        disk_model=vendor + model if len(vendor) == 8 else f"{vendor} {model}".strip(),
        disk_size=_int(_read(disk, "size")) * 512,
        sector_size=_int(_read(disk, "queue", "logical_block_size")),
        request_kb=_int(_read(disk, "queue", "max_sectors_kb")),
    )


def _mounts():
    """Device number -> (mount point, file system, read-only), without touching the disks."""
    mounts = {}
    for line in _read("/proc/self/mountinfo").splitlines():
        fields, _, rest = line.partition(" - ")
        _id, _parent, number, _root, point, options = fields.split(" ")[:6]
        for escape, char in (("\\040", " "), ("\\011", "\t"), ("\\012", "\n"), ("\\134", "\\")):
            point = point.replace(escape, char)
        mounts[number] = (point, rest.split(" ")[0], "ro" in options.split(","))
    return mounts


def find():
    """The connected iPod: its device, partition and mount point (empty when not mounted)."""
    try:
        names = sorted(n for n in os.listdir(SYS_BLOCK) if n.startswith("sd"))
    except OSError:
        return None
    mounts = _mounts()
    best = None
    for name in names:
        path = os.path.join(SYS_BLOCK, name)
        if not os.path.exists(os.path.join(path, "partition")):
            continue
        usb = usb_device(name)
        if not usb:
            continue
        point, fs, readonly = mounts.get(_read(path, "dev"), ("", "", False))
        found = Found(usb, f"/dev/{name}", point, fs, readonly)
        # the music partition is the mounted one, or the large one next to the firmware
        rank = (bool(point), _int(_read(path, "size")))
        if best is None or rank > best[0]:
            best = (rank, found)
    return best[1] if best else None


def is_plugged_in():
    """Whether an iPod is on the USB bus at all, even with its disk ejected."""
    try:
        return any(_is_ipod(os.path.join(SYS_USB, d)) for d in os.listdir(SYS_USB))
    except OSError:
        return False
