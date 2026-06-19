import subprocess
import zipfile

import pytest

from pixiv_mcp_server import downloader


@pytest.mark.asyncio
async def test_gif_conversion_uses_supported_options_and_preserves_last_delay(
    monkeypatch, tmp_path
):
    zip_path = tmp_path / "frames.zip"
    with zipfile.ZipFile(zip_path, "w") as archive:
        archive.writestr("000000.jpg", b"frame")

    captured = {}

    def fake_run(command, **kwargs):
        captured["command"] = command
        frame_list = tmp_path / "temp_frames" / "frame_list.txt"
        captured["frame_list"] = frame_list.read_text(encoding="utf-8")
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(downloader.subprocess, "run", fake_run)

    await downloader._sync_convert_ugoira(
        zip_path=str(zip_path),
        frames=[{"file": "000000.jpg", "delay": 120}],
        work_dir=str(tmp_path),
        output_path=str(tmp_path / "result.gif"),
        format="gif",
        gif_preset="ultrafast",
        gif_fps=24,
    )

    assert "-preset" not in captured["command"]
    assert "fps=24" in captured["command"][captured["command"].index("-filter:v") + 1]
    assert captured["frame_list"].count("file '000000.jpg'") == 2
