"""docker/reproducible_venv.py: the install times uv records leave the environment, nothing else."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _module() -> ModuleType:
    path = ROOT / "docker" / "reproducible_venv.py"
    spec = importlib.util.spec_from_file_location("reproducible_venv", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _dist_info(venv: Path, name: str, *, cache: bool) -> Path:
    info = venv / "lib" / "python3.12" / "site-packages" / f"{name}.dist-info"
    info.mkdir(parents=True)
    lines = [
        f"{name.split('-')[0]}/__init__.py,sha256=abc,10\n",
        f"{name}.dist-info/METADATA,sha256=def,20\n",
        f"{name}.dist-info/RECORD,,\n",
    ]
    if cache:
        (info / "uv_cache.json").write_text('{"timestamp": 1}', encoding="utf-8")
        lines.insert(2, f"{name}.dist-info/uv_cache.json,sha256=ghi,30\n")
    (info / "RECORD").write_text("".join(lines), encoding="utf-8")
    return info


def test_the_install_records_leave_with_their_lines(tmp_path: Path) -> None:
    module = _module()
    kit = _dist_info(tmp_path, "papaia_kit-0.2.0", cache=True)
    bff = _dist_info(tmp_path, "papaia_work_bff-0.1.0", cache=True)
    other = _dist_info(tmp_path, "httpx-0.28.1", cache=False)
    untouched = (other / "RECORD").read_text(encoding="utf-8")
    assert module.drop_install_records(tmp_path) == [
        "papaia_kit-0.2.0.dist-info",
        "papaia_work_bff-0.1.0.dist-info",
    ]
    for info in (kit, bff):
        assert not (info / "uv_cache.json").exists()
        record = (info / "RECORD").read_text(encoding="utf-8")
        assert "uv_cache.json" not in record
        assert record.count("\n") == 3
    assert (other / "RECORD").read_text(encoding="utf-8") == untouched


def test_a_record_without_the_line_stops_the_build(tmp_path: Path) -> None:
    module = _module()
    info = _dist_info(tmp_path, "papaia_kit-0.2.0", cache=False)
    (info / "uv_cache.json").write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="0 lines"):
        module.drop_install_records(tmp_path)
    assert module.main([str(tmp_path)]) == 1
    assert (info / "uv_cache.json").exists()


def test_the_command_line(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    module = _module()
    assert module.main([]) == 2
    assert module.main([str(tmp_path / "missing")]) == 2
    assert module.main([str(tmp_path)]) == 0
    assert "no package" in capsys.readouterr().out
