import io
import json
import shutil
from pathlib import Path

import nbformat
import pytest

from install_templates import SyncSummary, TemplateSyncError, sync_templates


def _write_source_template(
    repo_root: Path,
    folder_name: str = "folder-name",
    template_id: str = "runtime-id",
    category: str = "distribution-state-estimation",
) -> tuple[Path, Path]:
    template_dir = repo_root / "templates" / folder_name
    template_dir.mkdir(parents=True)
    template = {
        "id": template_id,
        "name": "Starter Template",
        "description": "A test template",
        "category": category,
        "createdAt": "2026-01-01T00:00:00.000Z",
        "nodes": [],
        "edges": [],
    }
    template_path = template_dir / "template.json"
    template_path.write_text(json.dumps(template), encoding="utf-8")

    notebook_path = template_dir / "notebook.ipynb"
    nbformat.write(nbformat.v4.new_notebook(), str(notebook_path))
    return template_path, notebook_path


def _write_settings(repo_root: Path) -> None:
    repo_root.mkdir(parents=True, exist_ok=True)
    settings = {
        "categories": ["distribution-state-estimation"],
        "compatible_versions": {},
    }
    (repo_root / "settings.json").write_text(
        json.dumps(settings), encoding="utf-8"
    )


def test_sync_copies_template_and_notebook_using_template_id(tmp_path: Path) -> None:
    repo_root = tmp_path / "oedisi-templates"
    _write_settings(repo_root)
    source_json, source_notebook = _write_source_template(repo_root)
    destination = tmp_path / "public_templates"

    result = sync_templates(repo_root, destination, assume_yes=True)

    target_dir = destination / "runtime-id"
    assert result == SyncSummary(added=1, updated=0, removed=0, unchanged=0, kept=0)
    assert (target_dir / "template.json").read_bytes() == source_json.read_bytes()
    assert (target_dir / "notebook.ipynb").read_bytes() == source_notebook.read_bytes()
    assert not (destination / "folder-name").exists()


def test_sync_validates_all_templates_before_copying(tmp_path: Path) -> None:
    repo_root = tmp_path / "oedisi-templates"
    _write_settings(repo_root)
    _write_source_template(repo_root, folder_name="valid")
    _write_source_template(
        repo_root,
        folder_name="invalid",
        template_id="invalid-id",
        category="not-a-valid-category",
    )
    destination = tmp_path / "public_templates"

    with pytest.raises(TemplateSyncError, match="Invalid or missing category"):
        sync_templates(repo_root, destination, assume_yes=True)

    assert not destination.exists()


def test_sync_dry_run_does_not_create_destination(tmp_path: Path) -> None:
    repo_root = tmp_path / "oedisi-templates"
    _write_settings(repo_root)
    _write_source_template(repo_root)
    destination = tmp_path / "public_templates"

    result = sync_templates(repo_root, destination, dry_run=True)

    assert result == SyncSummary(added=1, updated=0, removed=0, unchanged=0, kept=0)
    assert not destination.exists()


def test_sync_removes_templates_deleted_upstream_only_when_confirmed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo_root = tmp_path / "oedisi-templates"
    _write_settings(repo_root)
    _write_source_template(repo_root, folder_name="kept", template_id="kept-id")
    _write_source_template(repo_root, folder_name="dropped", template_id="dropped-id")
    destination = tmp_path / "public_templates"
    sync_templates(repo_root, destination, assume_yes=True)
    shutil.rmtree(repo_root / "templates" / "dropped")
    monkeypatch.setattr("sys.stdin", io.StringIO())

    dry_run = sync_templates(repo_root, destination, dry_run=True)
    non_interactive = sync_templates(repo_root, destination)

    assert dry_run == SyncSummary(added=0, updated=0, removed=1, unchanged=1, kept=0)
    assert non_interactive == SyncSummary(
        added=0, updated=0, removed=0, unchanged=1, kept=1
    )
    assert (destination / "dropped-id" / "template.json").is_file()

    confirmed = sync_templates(repo_root, destination, assume_yes=True)

    assert confirmed == SyncSummary(added=0, updated=0, removed=1, unchanged=1, kept=0)
    assert not (destination / "dropped-id").exists()
    assert (destination / "kept-id" / "template.json").is_file()


def test_sync_rejects_duplicate_template_ids(tmp_path: Path) -> None:
    repo_root = tmp_path / "oedisi-templates"
    _write_settings(repo_root)
    _write_source_template(repo_root, folder_name="first")
    _write_source_template(repo_root, folder_name="second")

    with pytest.raises(TemplateSyncError, match="Duplicate template id"):
        sync_templates(repo_root, tmp_path / "public_templates", assume_yes=True)
