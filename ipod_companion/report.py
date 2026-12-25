"""Everything the window shows, gathered in one go away from the interface."""
import os
from dataclasses import dataclass, field

from . import device, models, rockbox, storage


@dataclass
class Report:
    found: device.Found
    name: str
    model: models.Model
    rockbox: rockbox.Info | None
    library: rockbox.Library | None
    last_song: tuple | None
    usage: storage.Usage
    extra: dict = field(default_factory=dict)  # what the pages read for themselves


def gather(found, cancelled=lambda: False):
    root = found.root
    info = rockbox.info(root)
    usage = storage.measure(root, cancelled)
    if usage is None:
        return None
    target = info.target if info else device.PRODUCTS.get(found.usb.product_id, "")
    return Report(
        found=found,
        name=rockbox.ipod_name(root) or os.path.basename(root) or "iPod",
        model=models.identify(target, info.memory_mb if info else 0, found.usb.sector_size),
        rockbox=info,
        library=rockbox.library(root) if info else None,
        last_song=rockbox.last_song(root) if info else None,
        usage=usage,
    )
