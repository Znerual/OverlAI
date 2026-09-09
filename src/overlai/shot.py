"""The Shot: one screenshot, held in memory as PNG bytes.

Never written to disk by us. See docs/adr/0007 for why a Shot is sent at
native resolution; ``capture._load_and_delete`` covers why the portal's own
file is read and removed at once.
"""

import base64
import struct
from dataclasses import dataclass

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

# Above this the Shot is downscaled before sending. It is a guard against
# absurd inputs, not an optimisation: the server caps image resolution itself,
# so shrinking a normal screenshot costs text sharpness and saves no tokens.
MAX_PNG_BYTES = 4 * 1024 * 1024


@dataclass(frozen=True, repr=False)
class Shot:
    png: bytes
    width: int
    height: int

    def __repr__(self) -> str:
        # The default repr would dump megabytes of PNG into any log or
        # traceback that happens to mention a Shot.
        return f"Shot({self.width}x{self.height}, {self.size_bytes} bytes)"

    @classmethod
    def from_png(cls, raw: bytes) -> "Shot":
        """Wrap PNG bytes, reading the dimensions out of the IHDR header.

        Parsed by hand rather than through GdkPixbuf so that everything about
        a Shot except its capture stays testable without a display.
        """
        if not raw.startswith(PNG_SIGNATURE):
            return _reject("not a PNG")
        if len(raw) < 24 or raw[12:16] != b"IHDR":
            return _reject("not a PNG: no IHDR header")
        width, height = struct.unpack(">II", raw[16:24])
        if not width or not height:
            return _reject("PNG reports a zero dimension")
        return cls(png=raw, width=width, height=height)

    @property
    def data_uri(self) -> str:
        """The form the chat API takes an image in."""
        return "data:image/png;base64," + base64.b64encode(self.png).decode("ascii")

    @property
    def size_bytes(self) -> int:
        return len(self.png)

    @property
    def is_oversized(self) -> bool:
        return self.size_bytes > MAX_PNG_BYTES

    def label(self) -> str:
        return f"{self.width}×{self.height}, {self.size_bytes / 1024:.0f} KiB"


def _reject(reason: str) -> "Shot":
    raise ValueError(reason)
