"""The front end's symbols against the kit's sprite (D37 in docs/kit-integration.md).

`src/work-web/src/frame/Icon.tsx` lists the symbols the workplace draws (`SYMBOLS`); each of
them, and every `#pk-icon-<name>` written elsewhere in the front end, must be a drawing of the
sprite the frame serves under `/_kit/<version>/icons/sprite.svg`, the pinned kit's.
"""

import re
from pathlib import Path

from papaia_kit import ui_dist_dir

ROOT = Path(__file__).resolve().parents[2]
WEB = ROOT / "src/work-web/src"
ICON = WEB / "frame/Icon.tsx"


def _sprite() -> set[str]:
    text = (ui_dist_dir() / "icons/sprite.svg").read_text(encoding="utf-8")
    return set(re.findall(r'<symbol\b[^>]*\bid="pk-icon-([a-z0-9-]+)"', text))


def _listed() -> list[str]:
    source = ICON.read_text(encoding="utf-8")
    body = source.split("export const SYMBOLS = [", 1)[1].split("] as const;", 1)[0]
    return re.findall(r'"([a-z0-9-]+)"', body)


def test_every_listed_symbol_is_a_drawing_of_the_kits_sprite() -> None:
    listed = _listed()
    assert len(listed) > 50
    assert sorted(set(listed) - _sprite()) == []


def test_every_symbol_written_in_the_front_end_is_in_the_sprite() -> None:
    written = {
        name
        for path in WEB.rglob("*.ts*")
        for name in re.findall(r"#pk-icon-([a-z0-9-]+)", path.read_text(encoding="utf-8"))
    }
    # The actions menu writes its symbol itself; the loading state now draws through Icon.
    assert "ellipsis" in written
    assert sorted(written - _sprite()) == []
