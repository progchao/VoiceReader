"""Collect notices for the standalone app's actual Python runtime."""

import platform
import shutil
import ssl
import sys
import sysconfig
from email.parser import BytesParser
from pathlib import Path


def collect_notices(resources):
    notices = resources / "THIRD-PARTY"
    notices.mkdir()
    python_home = Path(sys.base_prefix)
    bundled_notices = python_home / "share" / "licenses"
    if bundled_notices.is_dir():
        shutil.copytree(bundled_notices, notices / "Python-Runtime")

    for name in ("LICENSE", "LICENSE.txt"):
        for directory in (python_home, Path(sysconfig.get_path("stdlib"))):
            source = directory / name
            if source.is_file():
                shutil.copyfile(source, notices / "Python-LICENSE.txt")
                break
        else:
            continue
        break

    runtime = resources / "runtime" / "_internal"
    components = [
        f"CPython {platform.python_version()} | https://www.python.org/downloads/",
        f"{ssl.OPENSSL_VERSION} | https://openssl-library.org/source/",
    ]
    for package in sorted(runtime.glob("*.dist-info")):
        metadata = BytesParser().parsebytes((package / "METADATA").read_bytes())
        name, version = metadata["Name"], metadata["Version"]
        components.append(f"{name} {version} | https://pypi.org/project/{name}/{version}/")
        licenses = package / "licenses"
        if licenses.is_dir():
            shutil.copytree(licenses, notices / package.name.removesuffix(".dist-info"))
    (notices / "COMPONENTS.txt").write_text("\n".join(components) + "\n", encoding="utf-8")


if __name__ == "__main__":
    collect_notices(Path(sys.argv[1]))
