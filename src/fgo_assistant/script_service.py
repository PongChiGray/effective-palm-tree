from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from pathlib import Path

from .script_dsl import ManualScript, parse_script


@dataclass(frozen=True)
class ScriptDocument:
    path: Path
    text: str
    modified_ns: int
    content_sha256: str
    script: ManualScript


class ScriptConflictError(RuntimeError):
    pass


class ScriptLibrary:
    """Versioned local script storage with traversal and overwrite protection."""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()

    def _resolve(self, name: str | Path) -> Path:
        candidate = Path(name)
        if candidate.suffix.lower() != ".fgo":
            candidate = candidate.with_suffix(".fgo")
        if candidate.is_absolute():
            resolved = candidate.resolve()
        else:
            resolved = (self.root / candidate).resolve()
        try:
            resolved.relative_to(self.root)
        except ValueError as error:
            raise ValueError("脚本必须位于配置的脚本库目录内。") from error
        return resolved

    def list(self) -> tuple[Path, ...]:
        if not self.root.exists():
            return ()
        return tuple(sorted(self.root.glob("*.fgo"), key=lambda path: path.name.casefold()))

    def load(self, name: str | Path) -> ScriptDocument:
        path = self._resolve(name)
        text = path.read_text(encoding="utf-8")
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        return ScriptDocument(
            path, text, path.stat().st_mtime_ns, digest, parse_script(text, source_name=path.stem)
        )

    def validate(self, text: str, *, source_name: str = "未命名脚本") -> ManualScript:
        return parse_script(text, source_name=source_name)

    def save(
        self,
        name: str | Path,
        text: str,
        *,
        expected_modified_ns: int | None = None,
        expected_sha256: str | None = None,
    ) -> ScriptDocument:
        path = self._resolve(name)
        script = self.validate(text, source_name=path.stem)
        if path.exists() and (expected_modified_ns is not None or expected_sha256 is not None):
            existing_text = path.read_text(encoding="utf-8")
            existing_sha256 = hashlib.sha256(existing_text.encode("utf-8")).hexdigest()
            changed_time = (
                expected_modified_ns is not None and path.stat().st_mtime_ns != expected_modified_ns
            )
            changed_content = expected_sha256 is not None and existing_sha256 != expected_sha256
            if changed_time or changed_content:
                raise ScriptConflictError(f"{path.name} 已被其他程序修改，请重新载入后再保存。")
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        temporary.write_text(text, encoding="utf-8")
        temporary.replace(path)
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        return ScriptDocument(path, text, path.stat().st_mtime_ns, digest, script)
