"""Optional offline network labels from the local Clash Verge MMDB files."""

from ipaddress import ip_address
import mmap
import os
from pathlib import Path

MARKER = b"\xab\xcd\xefMaxMind.com"


class _Database:
    """Read only the tree and value types used by GeoLite2 ASN and Country."""

    def __init__(self, data):
        self.data = data
        self.remaining = 512
        marker = data.rfind(MARKER, max(0, len(data) - 131072))
        if marker < 0:
            raise ValueError()
        self.base = marker + len(MARKER)
        meta, _ = self._value(self.base)
        self.count = meta["node_count"]
        self.width = meta["record_size"]
        self.version = meta["ip_version"]
        if (meta["binary_format_major_version"] != 2 or self.width not in (24, 28, 32)
                or self.version not in (4, 6) or type(self.count) is not int or self.count < 1):
            raise ValueError()
        self.stride = self.width // 4
        self.base = self.stride * self.count + 16
        if self.base > marker or data[self.base - 16:self.base] != bytes(16):
            raise ValueError()

    def _number(self, pos, size):
        if pos + size > len(self.data):
            raise ValueError()
        return int.from_bytes(self.data[pos:pos + size], "big")

    def _value(self, pos, depth=0):
        self.remaining -= 1
        if depth > 12 or self.remaining < 0:
            raise ValueError()
        kind, size = divmod(self.data[pos], 32)
        pos += 1
        if kind == 1:
            index, high = divmod(size, 8)
            n = index + 1
            offset = self._number(pos, n) + (0, 2048, 526336, 0)[index]
            if n < 4:
                offset += high << (8 * n)
            return self._value(self.base + offset, depth + 1)[0], pos + n
        if kind == 0:
            kind = self.data[pos] + 7
            pos += 1
        if size >= 29:
            n = size - 28
            size = (29, 285, 65821)[n - 1] + self._number(pos, n)
            pos += n
        if kind in (7, 11):
            if size > 128:
                raise ValueError()
            obj = {} if kind == 7 else []
            for _ in range(size):
                item, pos = self._value(pos, depth + 1)
                if kind == 7:
                    if not isinstance(item, str):
                        raise ValueError()
                    obj[item], pos = self._value(pos, depth + 1)
                else:
                    obj.append(item)
            return obj, pos
        if kind == 2 and size <= 2048 and pos + size <= len(self.data):
            return self.data[pos:pos + size].decode("utf8"), pos + size
        if kind in (5, 6, 9, 10) and size <= 16:
            return self._number(pos, size), pos + size
        if kind == 14 and size in (0, 1):
            return bool(size), pos
        raise ValueError()

    def lookup(self, address):
        ip = ip_address(address)
        if ip.version > self.version:
            return {}
        node, bits = 0, int(ip)
        for shift in reversed(range(128 if self.version == 6 else 32)):
            if node >= self.count:
                break
            offset = node * self.stride
            right = (bits >> shift) & 1
            if self.width == 28:
                # The middle byte shares the two high nibbles of the child pointers.
                high = self.data[offset + 3]
                node = ((high & 15) if right else high >> 4) << 24
                node |= self._number(offset + 4 * right, 3)
            else:
                n = self.stride // 2
                node = self._number(offset + n * right, n)
        if node < self.count + 16:
            return {}
        value, _ = self._value(self.base + node - self.count - 16)
        return value if isinstance(value, dict) else {}


def local_record(address, database):
    # Never download databases or submit one route's IP through another route.
    if database not in ("ASN", "Country") or not os.environ.get("APPDATA"):
        return {}
    try:
        folders = Path(os.environ["APPDATA"]).glob("*verge*")
        files = [d / (database + ".mmdb") for d in folders if (d / (database + ".mmdb")).is_file()]
        if len(files) == 1 and 0 < files[0].stat().st_size <= 128 * 1024 * 1024:
            with files[0].open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
                return _Database(data).lookup(address)
    except (OSError, ValueError, IndexError, KeyError, TypeError, OverflowError):
        pass
    return {}
