from pathlib import Path

import pytest

from fgo_assistant.script_service import ScriptConflictError, ScriptLibrary


def test_script_library_validates_and_round_trips(tmp_path: Path) -> None:
    library = ScriptLibrary(tmp_path)
    saved = library.save("farm", "@name test\nwait battle\n")
    assert saved.path == tmp_path / "farm.fgo"
    assert library.load("farm").script.name == "test"


def test_script_library_rejects_path_traversal(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="脚本库目录"):
        ScriptLibrary(tmp_path).save("../outside", "wait battle")


def test_script_library_detects_external_edit(tmp_path: Path) -> None:
    library = ScriptLibrary(tmp_path)
    document = library.save("farm", "wait battle")
    document.path.write_text("wait other", encoding="utf-8")
    with pytest.raises(ScriptConflictError):
        library.save(
            "farm",
            "wait battle",
            expected_modified_ns=document.modified_ns,
            expected_sha256=document.content_sha256,
        )
