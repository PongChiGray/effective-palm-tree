from __future__ import annotations

from fgo_assistant.cleanup import CleanupManager


def test_cleanup_removes_only_regenerable_files(tmp_path):
    (tmp_path / "build-old").mkdir()
    (tmp_path / "build-old" / "app.exe").write_bytes(b"build")
    (tmp_path / "assets" / "servant_catalog").mkdir(parents=True)
    (tmp_path / "assets" / "servant_catalog" / "001.png").write_bytes(b"catalog")
    (tmp_path / ".fgo-assistant" / "material-catalog").mkdir(parents=True)
    (tmp_path / ".fgo-assistant" / "material-catalog" / "items.json").write_text("{}")
    (tmp_path / ".fgo-assistant" / "material-snapshot.invalid-1.json").write_text("{}")
    (tmp_path / ".fgo-assistant" / "roster-review").mkdir()
    (tmp_path / ".fgo-assistant" / "roster-review" / "confirmations.json").write_text("{}")
    (tmp_path / ".fgo-assistant" / "material-snapshot.json").write_text("{}")
    (tmp_path / "assets" / "templates").mkdir(parents=True)
    (tmp_path / "assets" / "templates" / "battle.png").write_bytes(b"template")

    manager = CleanupManager(tmp_path)
    report = manager.inspect()

    assert report.count == 4
    assert "可清理" in report.summary()
    manager.clean(report)

    assert not (tmp_path / "build-old").exists()
    assert not (tmp_path / "assets" / "servant_catalog").exists()
    assert not (tmp_path / ".fgo-assistant" / "material-catalog").exists()
    assert not (tmp_path / ".fgo-assistant" / "material-snapshot.invalid-1.json").exists()
    assert (tmp_path / ".fgo-assistant" / "roster-review" / "confirmations.json").exists()
    assert (tmp_path / ".fgo-assistant" / "material-snapshot.json").exists()
    assert (tmp_path / "assets" / "templates" / "battle.png").exists()
