"""Opt-in installation of the bundled script for one Clash Verge profile."""
from contextlib import contextmanager
from dataclasses import dataclass, field
from hashlib import sha256
import os
from pathlib import Path
import re
import stat
import tempfile

from .i18n import Message


BUNDLE = Path(__file__).resolve().parents[1] / "extensions" / "gpt-us.js"
CLIENTS = ("io.github.fqfqgo.clash-verge-for-v2free", "io.github.clash-verge-rev.clash-verge-rev")
MARKER = b"// olk-clash-tools "
LIMIT = 1024 * 1024


class ExtensionError(Exception):
    def __init__(self, key, **values):
        super().__init__(Message(key, **values))


def _check(path, directory=False):
    info = path.lstat()
    valid = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and info.st_nlink == 1
    if not valid or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ExtensionError("extension.unsafe")


def _read(path):
    _check(path)
    with path.open("rb") as stream:
        data = stream.read(LIMIT + 1)
    if len(data) > LIMIT:
        raise ExtensionError("extension.unsafe")
    return data


def _identifier(value):
    match = re.fullmatch(r"""(['"]?)([A-Za-z0-9_-]{1,80})\1""", value)
    if not match:
        raise ExtensionError("extension.profile")
    return match[2]


def _mapping(lines, indent):
    """Read direct fields only in Verge's serialized, two-space block layout."""
    result = {}
    for line in lines:
        if len(line) - len(line.lstrip()) != indent or line.lstrip().startswith("- "):
            continue  # Nested lists such as selected proxies are irrelevant.
        match = re.fullmatch(r"([\w-]+):(?: +(.*))?", line[indent:])
        if not match or match[1] in result:
            raise ExtensionError("extension.profile")
        result[match[1]] = match[2] or ""
    return result


def _profile(data):
    # Accept only the known profiles.yaml layout. Never deserialize a subscription,
    # evaluate YAML tags, or use an arbitrary path from a profile.
    lines = [s.rstrip() for s in data.decode("utf-8-sig").split("\n")
             if s.strip() and not s.lstrip().startswith("#")]
    top = _mapping(lines, 0)
    current = _identifier(top.get("current", ""))
    if top.get("items") != "" or any(s.lstrip(" ").startswith("\t") for s in lines):
        raise ExtensionError("extension.profile")
    entries = lines[lines.index("items:") + 1:]
    indent = 2 if entries and entries[0].startswith("  - ") else 0
    blocks = []
    for line in entries:
        if line.startswith(" " * indent + "- uid: "):
            blocks.append([" " * (indent + 2) + line[indent + 2:]])
        elif blocks and line.startswith(" " * (indent + 2)):
            blocks[-1].append(line)
        else:
            raise ExtensionError("extension.profile")
    items = {}
    links = {}
    for block in blocks:
        item = _mapping(block, indent + 2)
        uid = _identifier(item["uid"])
        if uid in items:
            raise ExtensionError("extension.profile")
        items[uid] = item
        if item.get("option", "null") != "null":
            if item["option"]:
                raise ExtensionError("extension.profile")
            start = block.index(" " * (indent + 2) + "option:") + 1
            end = next((i for i in range(start, len(block))
                        if not block[i].startswith(" " * (indent + 4))), len(block))
            option = _mapping(block[start:end], indent + 4)
            if "script" in option:
                links[uid] = _identifier(option["script"])

    script = links.get(current)
    if (items.get(current, {}).get("type") not in ("local", "remote")
            or not script or script.lower() == "script"
            or sum(value.lower() == script.lower() for value in links.values()) != 1
            or items.get(script, {}).get("type") != "script"):
        raise ExtensionError("extension.profile")
    filename = script + ".js"
    if (items[script].get("file") != filename
            or sum(x.get("file", "").strip("'\"").lower() == filename.lower() for x in items.values()) != 1
            or re.fullmatch(r"(?i:con|aux|prn|nul|com\d|lpt\d)", script)):
        raise ExtensionError("extension.unsafe")
    name = items[current].get("name", "")
    label = name if re.fullmatch(r"[\w .()+-]{1,64}", name) else current
    return current, label, filename


def _target():
    root = Path(os.environ.get("APPDATA", ""))
    if not root.is_absolute():
        raise ExtensionError("extension.client")
    folders = [root / name for name in CLIENTS if (root / name / "profiles.yaml").is_file()]
    if len(folders) != 1:
        raise ExtensionError("extension.client")
    folder = folders[0]
    for directory in (root, folder, folder / "profiles"):
        _check(directory, directory=True)
    uid, label, filename = _profile(_read(folder / "profiles.yaml"))
    return uid, label, folder / "profiles" / filename


def _managed(uid, filename, original, body):
    # Bind the recovery copy to the profile, target file and installed bytes.
    digest = sha256(b"\0".join((uid.encode(), filename.encode(), sha256(original).digest(), body)))
    return MARKER + b"v1 " + digest.hexdigest().encode() + b"\n" + body


@contextmanager
def _staged(folder, data):
    """Finish writing in the same directory before publishing either file."""
    stream = tempfile.NamedTemporaryFile(dir=folder, prefix=".olk-", delete=False)
    temp = Path(stream.name)
    try:
        with stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        yield temp
    finally:
        temp.unlink(missing_ok=True)


def _save_original(path, data):
    with _staged(path.parent, data) as temp:
        if os.name == "nt":
            os.rename(temp, path)  # On Windows this refuses an existing destination.
        else:
            os.link(temp, path)


@dataclass(frozen=True)
class Change:
    path: Path
    label: str
    before: bytes = field(repr=False)
    after: bytes = field(repr=False)
    backup: bytes | None = field(repr=False)
    restore: bool

    @property
    def prompt(self):
        key = "extension.confirmRestore" if self.restore else (
            "extension.confirmUpdate" if self.backup is not None else "extension.confirmEnable")
        return Message(key, profile=self.label, file=self.path.name)

    @property
    def copy(self):
        return self.path.with_suffix(".js.olk-backup")

    def apply(self):
        # Re-resolve after the native confirmation dialog, including any profile
        # switch, script edits, or change to the recovery copy or bundled script.
        if prepare(self.restore) != self:
            raise ExtensionError("extension.changed")
        if self.restore:
            os.replace(self.copy, self.path)
            return Message("extension.restored")

        original = self.before if self.backup is None else self.backup
        with _staged(self.path.parent, self.after) as temp:
            if self.backup is None:
                _save_original(self.copy, original)
            try:
                if _read(self.path) != self.before or _read(self.copy) != original:
                    raise ExtensionError("extension.changed")
                os.replace(temp, self.path)
            except (OSError, ExtensionError):
                # Never discard a recovery copy after an external edit.
                if self.backup is None and _read(self.path) == original and _read(self.copy) == original:
                    self.copy.unlink()
                raise
        return Message("extension.saved")


def prepare(restore):
    uid, label, path = _target()
    before = _read(path)
    try:
        backup = _read(path.with_suffix(".js.olk-backup"))
    except FileNotFoundError:
        backup = None
    if backup is not None:
        body = before.partition(b"\n")[2]
        if _managed(uid, path.name, backup, body) != before:
            raise ExtensionError("extension.conflict", file=path.name)
    elif before.startswith(MARKER):
        raise ExtensionError("extension.conflict", file=path.name)
    elif restore:
        raise ExtensionError("extension.noBackup")

    if restore:
        after = backup
    else:
        script = _read(BUNDLE).replace(b"\r\n", b"\n")
        if not script.startswith(b"function main(") or not script.rstrip().endswith(b"}"):
            raise ExtensionError("extension.bundle")
        current = before.removeprefix(b"\xef\xbb\xbf").replace(b"\r\n", b"\n")
        if backup is None and current.strip() == script.strip():
            raise ExtensionError("extension.manual")
        after = _managed(uid, path.name, before if backup is None else backup, script)
        if len(after) > LIMIT:
            raise ExtensionError("extension.bundle")
        if before == after:
            raise ExtensionError("extension.already")
    return Change(path, label, before, after, backup, restore)
