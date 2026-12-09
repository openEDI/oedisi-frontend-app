"""Sync public templates and their notebooks from the OEDISI templates repo.

Usage:
    uv run server/install_templates.py
    uv run server/install_templates.py --dry-run
    uv run server/install_templates.py --yes

Set OEDISI_TEMPLATES to the root of a local oedisi-templates checkout.
Imported files are stored under data/public_templates/<template-id>/ and are
shared read-only defaults; user templates remain in their per-user directory.
data/public_templates/ mirrors the repository, so templates removed upstream are
removed here too. Updates and removals ask for confirmation; without an
interactive terminal they are kept unless --yes is given.
"""

import argparse
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path
from typing import NamedTuple

import nbformat

SERVER_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SERVER_DIR.parent
DATA_DIR = PROJECT_ROOT / "data"
PUBLIC_TEMPLATES_DIR = DATA_DIR / "public_templates"
TEMPLATE_ID_PATTERN = re.compile(r"^[a-zA-Z0-9_-]+$")


class TemplateSyncError(ValueError):
    """Raised when the source repository does not contain a valid template catalog."""


class SyncSummary(NamedTuple):
    added: int
    updated: int
    removed: int
    unchanged: int
    kept: int


def _read_json(path: Path) -> object:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise TemplateSyncError(f"Unable to read valid JSON from {path}: {exc}") from exc


def _validate_catalog(templates_root: Path) -> list[tuple[str, Path, Path]]:
    settings_path = templates_root / "settings.json"
    settings = _read_json(settings_path)
    if not isinstance(settings, dict):
        raise TemplateSyncError(f"Expected an object in {settings_path}")

    categories = settings.get("categories")
    if (
        not isinstance(categories, list)
        or not categories
        or any(not isinstance(item, str) or not item.strip() for item in categories)
        or len(categories) != len(set(categories))
    ):
        raise TemplateSyncError(
            "settings.json must define a non-empty list of unique category strings"
        )
    valid_categories = set(categories)

    templates_dir = templates_root / "templates"
    if not templates_dir.is_dir():
        raise TemplateSyncError(f"Templates directory not found: {templates_dir}")

    validated: list[tuple[str, Path, Path]] = []
    seen_ids: set[str] = set()
    for template_dir in sorted(templates_dir.iterdir()):
        if not template_dir.is_dir() or template_dir.name.startswith("."):
            continue

        template_path = template_dir / "template.json"
        notebook_path = template_dir / "notebook.ipynb"
        if not template_path.is_file():
            raise TemplateSyncError(f"Required file missing: {template_path}")
        if not notebook_path.is_file():
            raise TemplateSyncError(f"Required file missing: {notebook_path}")

        template = _read_json(template_path)
        if not isinstance(template, dict):
            raise TemplateSyncError(f"Expected an object in {template_path}")
        template_id = template.get("id")
        if (
            not isinstance(template_id, str)
            or not TEMPLATE_ID_PATTERN.fullmatch(template_id)
        ):
            raise TemplateSyncError(f"Invalid or missing template id in {template_path}")
        if template_id in seen_ids:
            raise TemplateSyncError(f"Duplicate template id '{template_id}'")
        seen_ids.add(template_id)

        for field in ("name", "description", "createdAt"):
            if not isinstance(template.get(field), str):
                raise TemplateSyncError(
                    f"Template {field} must be a string in {template_path}"
                )
        if not isinstance(template.get("nodes"), list):
            raise TemplateSyncError(f"Template nodes must be an array in {template_path}")
        if not isinstance(template.get("edges"), list):
            raise TemplateSyncError(f"Template edges must be an array in {template_path}")
        category = template.get("category")
        if not isinstance(category, str) or category not in valid_categories:
            raise TemplateSyncError(
                f"Invalid or missing category in {template_path}: {category!r}"
            )

        try:
            notebook = nbformat.read(str(notebook_path), as_version=4)
            nbformat.validate(notebook)
        except (OSError, ValueError, nbformat.ValidationError) as exc:
            raise TemplateSyncError(
                f"Invalid notebook {notebook_path}: {exc}"
            ) from exc

        validated.append((template_id, template_path, notebook_path))

    if not validated:
        raise TemplateSyncError(f"No template folders found in {templates_dir}")
    return validated


def _confirm(question: str, assume_yes: bool) -> bool:
    if assume_yes:
        return True
    if not sys.stdin.isatty():
        return False
    answer = input(f"{question} [y/N] ").strip().lower()
    return answer in ("y", "yes")


def _copy_file(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{destination.name}.", dir=destination.parent
    )
    os.close(fd)
    temporary_path = Path(temporary_name)
    try:
        shutil.copy2(source, temporary_path)
        os.replace(temporary_path, destination)
    finally:
        temporary_path.unlink(missing_ok=True)


def sync_templates(
    templates_root: Path,
    destination: Path = PUBLIC_TEMPLATES_DIR,
    *,
    assume_yes: bool = False,
    dry_run: bool = False,
) -> SyncSummary:
    """Validate the catalog and mirror it into the destination directory."""
    templates_root = templates_root.expanduser().resolve()
    if not templates_root.is_dir():
        raise TemplateSyncError(f"Templates repository not found: {templates_root}")

    validated = _validate_catalog(templates_root)
    added = updated = removed = unchanged = kept = 0

    for template_id, source_json, source_notebook in validated:
        target_dir = destination / template_id
        if target_dir.is_symlink() or (target_dir.exists() and not target_dir.is_dir()):
            raise TemplateSyncError(f"Invalid destination directory: {target_dir}")
        target_json = target_dir / "template.json"
        target_notebook = target_dir / "notebook.ipynb"
        sources = (
            (source_json, target_json),
            (source_notebook, target_notebook),
        )
        changed = [
            not target.is_file() or source.read_bytes() != target.read_bytes()
            for source, target in sources
        ]
        if not any(changed):
            unchanged += 1
            print(f"Unchanged: {template_id}")
            continue

        is_update = target_json.exists() or target_notebook.exists()
        action = "Update" if is_update else "Add"
        if dry_run:
            print(f"Would {action.lower()}: {template_id}")
            if is_update:
                updated += 1
            else:
                added += 1
            continue
        if is_update and not _confirm(
            f"{action} public template '{template_id}' from upstream?", assume_yes
        ):
            kept += 1
            print(f"Kept existing public template: {template_id}")
            continue

        for source, target in sources:
            _copy_file(source, target)
        if is_update:
            updated += 1
            print(f"Updated public template: {template_id}")
        else:
            added += 1
            print(f"Added public template: {template_id}")

    catalog_ids = {template_id for template_id, _, _ in validated}
    stale_dirs = (
        sorted(
            path
            for path in destination.iterdir()
            if path.is_dir()
            and not path.is_symlink()
            and not path.name.startswith(".")
            and path.name not in catalog_ids
        )
        if destination.is_dir()
        else []
    )
    for stale_dir in stale_dirs:
        template_id = stale_dir.name
        if dry_run:
            removed += 1
            print(f"Would remove: {template_id}")
            continue
        if not _confirm(
            f"Remove public template '{template_id}' (no longer upstream)?", assume_yes
        ):
            kept += 1
            print(f"Kept public template no longer upstream: {template_id}")
            continue
        shutil.rmtree(stale_dir)
        removed += 1
        print(f"Removed public template: {template_id}")

    return SyncSummary(added, updated, removed, unchanged, kept)


def resolve_templates_root() -> Path:
    source = os.environ.get("OEDISI_TEMPLATES")
    if not source:
        raise TemplateSyncError(
            "OEDISI_TEMPLATES is not set. Set it to the root of a local "
            "oedisi-templates checkout, for example:\n"
            '    export OEDISI_TEMPLATES="$HOME/dev/oedisi-templates"'
        )
    path = Path(source).expanduser().resolve()
    if not path.is_dir():
        raise TemplateSyncError(f"OEDISI_TEMPLATES directory not found: {path}")
    return path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="validate and show planned changes without copying files",
    )
    parser.add_argument(
        "-y",
        "--yes",
        action="store_true",
        help="accept all updates and removals of existing public templates",
    )
    args = parser.parse_args()

    try:
        summary = sync_templates(
            resolve_templates_root(),
            assume_yes=args.yes,
            dry_run=args.dry_run,
        )
    except TemplateSyncError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    print(
        "\nTemplate sync complete: "
        f"{summary.added} added, {summary.updated} updated, "
        f"{summary.removed} removed, {summary.unchanged} unchanged, "
        f"{summary.kept} kept."
    )
    if summary.kept and not sys.stdin.isatty():
        print("Updates and removals need confirmation; re-run with --yes to apply them.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
