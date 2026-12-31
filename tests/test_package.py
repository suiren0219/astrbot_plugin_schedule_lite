"""用实际发布脚本验证市场包体和节日素材清单。"""

import runpy
import sys
from pathlib import Path
from zipfile import ZipFile

from schedule_lite_core.render import FESTIVAL_ART, LEGACY_ART


def test_market_zip_size_and_festival_assets(tmp_path, monkeypatch):
    root = Path(__file__).resolve().parents[1]
    script = root / ".github" / "build_zip.py"
    output = tmp_path / "plugin.zip"
    build = runpy.run_path(str(script))
    monkeypatch.setattr(sys, "argv", [str(script), str(output)])
    assert build["main"]() == 0
    assert output.stat().st_size < 16 * 1024 * 1024

    prefix = "astrbot_plugin_schedule_lite/schedule_lite_core/"
    assets = prefix + "festival_assets/"
    with ZipFile(output) as archive:
        names = set(archive.namelist())
        assert prefix + "season_dates.json" in names
        assert prefix + "festival_messages.py" in names
        assert {assets + filename for filename in FESTIVAL_ART.values()} <= names
        legacy = {assets + filename for files in LEGACY_ART.values() for filename in files}
        assert len(LEGACY_ART) == 7 and len(legacy) == 9
        assert {p for p in names if p.startswith(assets) and p.endswith(".png")} == legacy
        assert assets + "SOURCES.md" in names
        for license_file in (root / "schedule_lite_core/festival_assets/licenses").glob("*.txt"):
            assert assets + "licenses/" + license_file.name in names
