"""The Windows build names one version everywhere (checklist 1.13).

The version is read once from app/__init__.py. The Windows workflow passes
it to the Inno Setup installer as AppVersion, and checks the built exe's
version resource against it. The release asset names are kept stable on
purpose (the download links point at them), so the version is carried
inside the files, not in their names. These read the workflow and installer
as text, so they run on every platform.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "windows.yml"
ISS = ROOT / "packaging" / "windows" / "SlowBooksPro.iss"
INIT = ROOT / "app" / "__init__.py"


def _workflow():
    return WORKFLOW.read_text(encoding="utf-8")


def test_the_version_is_read_from_the_one_source():
    text = _workflow()
    assert 'Select-String -Path app/__init__.py -Pattern \'__version__ = "(.+)"\''
    assert '"APP_VERSION=$ver"' in text
    assert re.search(r'__version__ = "[^"]+"', INIT.read_text(encoding="utf-8"))


def test_the_installer_is_stamped_with_that_version():
    iss = ISS.read_text(encoding="utf-8")
    assert "AppVersion={#AppVersion}" in iss
    assert '/DAppVersion=$env:APP_VERSION' in _workflow()


def test_the_exe_version_resource_is_checked_against_the_source_version():
    text = _workflow()
    assert "ProductVersion -ne $expected" in text
    assert "FileVersion -ne $expected" in text
