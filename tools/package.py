"""Build the Windows x64 distribution from an explicit source allowlist."""
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import subprocess
import sys
from urllib.request import urlopen
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = "olk-clash-tools"
URL = "https://www.python.org/ftp/python/3.15.3/python-3.15.3-embed-amd64.zip"
DIGEST = "7a81e95e5d28752c0a22b3eb6511738ce22749c78d58785bcd41678477b1be50"
FILES = (
    "LICENSE", "README.md", "Start.cmd", "app.pyw", "Cleanup.exe",
    "CONTRIBUTING.md", "docs/guide.md", "locales/en.json", "locales/zh-CN.json", "meter/i18n.py",
    "cleanup/build.cmd", "cleanup/Locale.cs", "cleanup/Monitor.cs", "cleanup/Storage.cs", "cleanup/Program.cs",
    "extensions/gpt-us.js", "meter/__init__.py", "meter/model.py", "meter/pipe.py", "meter/extension.py",
    "meter/service.py", "meter/guard.py", "meter/tray.py", "meter/egress.py", "meter/geo.py",
    "web/index.html", "web/traffic-meter.ico",
    "web/style.css", "web/app.js", "tools/package.py",
    "tests/__init__.py", "tests/test_meter.py", "tests/test_storage.py", "tests/test_i18n.py",
    "tests/test_cleanup.py", "tests/test_guard.py", "tests/test_egress.py", "tests/CleanupFixture.cs",
    "tests/us_nodes.cjs", "tests/egress_ui.cjs", "tests/test_extension.py",
)


def build():
    if len(sys.argv) > 2:
        raise SystemExit("Usage: python tools/package.py [python-embed-amd64.zip]")
    if len(sys.argv) == 2:
        runtime = Path(sys.argv[1]).read_bytes()
    else:
        with urlopen(URL, timeout=90) as response:
            runtime = response.read()
    if sha256(runtime).hexdigest() != DIGEST:
        raise SystemExit("The embedded CPython distribution could not be verified.")
    subprocess.run([str(ROOT / "cleanup" / "build.cmd")], cwd=ROOT, check=True)
    output = ROOT / "dist" / (PACKAGE + "-windows-x64.zip")
    output.parent.mkdir(exist_ok=True)
    partial = output.with_suffix(".zip.part")
    with ZipFile(partial, "w", ZIP_DEFLATED) as archive:
        for name in FILES:
            archive.write(ROOT / name, PACKAGE + "/" + name)
        with ZipFile(BytesIO(runtime)) as embedded:
            for name in embedded.namelist():
                archive.writestr(PACKAGE + "/runtime/" + name, embedded.read(name))
    with ZipFile(partial) as archive:
        if archive.testzip() is not None:
            raise SystemExit("The generated archive failed its integrity check.")
    partial.replace(output)
    print(output, output.stat().st_size, "bytes")


if __name__ == "__main__":
    build()
