import asyncio
import stat
from datetime import datetime, timezone
from pathlib import Path

import nbformat
import pytest
from fastapi import HTTPException
from tornado.web import HTTPError

import main as server_main


@pytest.fixture(autouse=True)
def _isolated_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    data_dir = tmp_path / "data"
    templates_dir = data_dir / "templates"
    public_templates_dir = data_dir / "public_templates"
    runs_dir = tmp_path / "runs"
    monkeypatch.setattr(server_main, "DATA_DIR", data_dir)
    monkeypatch.setattr(server_main, "TEMPLATES_DIR", templates_dir)
    monkeypatch.setattr(server_main, "PUBLIC_TEMPLATES_DIR", public_templates_dir)
    monkeypatch.setattr(server_main, "RUNS_DIR", runs_dir)
    server_main.runs.clear()
    yield
    server_main.runs.clear()


def _write_template_json(user: str, template_id: str) -> None:
    template = {
        "id": template_id,
        "name": "Test Template",
        "description": "desc",
        "createdAt": "2026-01-01T00:00:00.000Z",
        "nodes": [],
        "edges": [],
    }
    path = server_main._user_templates_dir(user) / f"{template_id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    server_main._atomic_write_json(path, template)


def _write_public_template(template_id: str) -> Path:
    template = {
        "id": template_id,
        "name": "Public Template",
        "description": "Shared starter template",
        "category": "distribution-state-estimation",
        "createdAt": "2026-01-01T00:00:00.000Z",
        "nodes": [],
        "edges": [],
    }
    path = server_main._public_template_path(template_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    server_main._atomic_write_json(path, template)
    return path


def _write_notebook(path: Path, code: str) -> None:
    nb = nbformat.v4.new_notebook()
    nb.cells = [nbformat.v4.new_code_cell(code)]
    path.parent.mkdir(parents=True, exist_ok=True)
    nbformat.write(nb, str(path))


def test_delete_template_removes_template_notebook_artifacts() -> None:
    user = "dev"
    template_id = "1783971109414"
    _write_template_json(user, template_id)

    template_nb_path = server_main._template_notebook_path(user, template_id)
    _write_notebook(template_nb_path, 'DATA_DIR = r""')
    assert template_nb_path.exists()

    resp = server_main.delete_template(template_id, user)

    assert resp["success"] is True
    assert not server_main._template_path(user, template_id).exists()
    assert not template_nb_path.parent.exists()


def test_public_templates_are_available_to_every_user_and_private_copy_wins() -> None:
    _write_public_template("shared-template")

    alice_templates = server_main.list_templates("alice")
    bob_templates = server_main.list_templates("bob")
    assert alice_templates[0]["id"] == "shared-template"
    assert alice_templates[0]["isPublic"] is True
    assert bob_templates[0]["id"] == "shared-template"
    assert bob_templates[0]["isPublic"] is True

    _write_template_json("alice", "shared-template")
    alice_template = server_main.list_templates("alice")[0]
    bob_template = server_main.list_templates("bob")[0]
    assert alice_template["name"] == "Test Template"
    assert alice_template["isPublic"] is False
    assert bob_template["name"] == "Public Template"
    assert bob_template["isPublic"] is True


def test_updating_public_template_creates_private_copy() -> None:
    public_path = _write_public_template("shared-template")
    original_public = server_main._read_template(public_path)

    public_template = server_main.get_template("shared-template", "alice")
    assert public_template["isPublic"] is True

    server_main.update_template(
        "shared-template",
        {
            "name": "Alice's copy",
            "description": "Private version",
            "nodes": [],
            "edges": [],
        },
        "alice",
    )

    private_path = server_main._template_path("alice", "shared-template")
    assert private_path.is_file()
    assert server_main._read_template(private_path)["name"] == "Alice's copy"
    assert server_main._read_template(public_path) == original_public
    assert server_main.get_template("shared-template", "alice")["isPublic"] is False
    assert server_main.get_template("shared-template", "bob")["isPublic"] is True


def test_public_template_cannot_be_deleted() -> None:
    public_path = _write_public_template("shared-template")

    with pytest.raises(HTTPException) as exc:
        server_main.delete_template("shared-template", "alice")

    assert exc.value.status_code == 403
    assert public_path.is_file()


def test_public_notebook_preview_is_read_only_and_refreshed_after_resync() -> None:
    template_id = "shared-template"
    _write_public_template(template_id)
    public_notebook = server_main._public_template_notebook_path(template_id)
    _write_notebook(public_notebook, "print('v1')")
    preview = server_main._public_notebook_preview_path("alice", template_id)

    status = server_main.get_template_notebook_status(template_id, "alice")
    assert status["exists"] is False
    assert status["is_public"] is True
    assert not server_main._user_runs_dir("alice").exists()

    created = server_main.create_template_notebook(template_id, "alice")
    assert created["jupyter_url"].endswith(
        f"/alice/_public_notebooks/{template_id}/notebook.ipynb"
    )
    assert preview.read_bytes() == public_notebook.read_bytes()
    assert not preview.stat().st_mode & stat.S_IWUSR
    assert server_main.get_template_notebook_status(template_id, "alice")["exists"]

    _write_notebook(public_notebook, "print('v2')")
    assert not server_main.get_template_notebook_status(template_id, "alice")["exists"]
    assert nbformat.read(str(preview), as_version=4).cells[0].source == "print('v1')"

    assert server_main.create_template_notebook(template_id, "alice")["created"]
    assert nbformat.read(str(preview), as_version=4).cells[0].source == "print('v2')"

    with pytest.raises(HTTPException) as exc:
        server_main.delete_template_notebook(template_id, "alice")
    assert exc.value.status_code == 403
    assert public_notebook.is_file()


def test_runs_and_copies_of_public_template_use_synced_notebook() -> None:
    template_id = "shared-template"
    _write_public_template(template_id)
    _write_notebook(
        server_main._public_template_notebook_path(template_id),
        'DATA_DIR = r""\nprint("synced")',
    )
    # A leftover per-user copy must not shadow the synced public notebook.
    _write_notebook(
        server_main._template_notebook_path("alice", template_id),
        'DATA_DIR = r""\nprint("stale")',
    )

    run_dir = server_main._user_runs_dir("alice") / "run-public"
    assert server_main._copy_template_notebook_to_run("alice", template_id, run_dir)
    run_code = nbformat.read(
        str(run_dir / server_main.NOTEBOOK_FILENAME), as_version=4
    ).cells[0].source
    assert 'print("synced")' in run_code
    assert f'DATA_DIR = r"{run_dir}"' in run_code

    server_main.create_template(
        _new_template_payload("alice-copy"),
        "alice",
        original_template_id=template_id,
    )

    copied_notebook = server_main._template_notebook_path("alice", "alice-copy")
    assert 'print("synced")' in nbformat.read(
        str(copied_notebook), as_version=4
    ).cells[0].source


def test_save_notebook_to_template_rejects_public_template() -> None:
    user = "alice"
    template_id = "shared-template"
    run_id = "5d0f2c8f0a7e4c4f9d3b6a1e2f4c8b7a"
    _write_public_template(template_id)
    run_dir = server_main._user_runs_dir(user) / run_id
    _write_notebook(server_main._notebook_path(user, run_id), 'DATA_DIR = r""')
    server_main.runs[run_id] = server_main.RunRecord(
        pid=4,
        user=user,
        started_at=datetime.now(timezone.utc),
        template_id=template_id,
        run_dir=run_dir,
        name="run",
        status="done",
    )

    assert server_main.get_notebook_status(run_id, user)["template_is_public"] is True
    with pytest.raises(HTTPException) as exc:
        server_main.save_notebook_to_template(run_id, user)

    assert exc.value.status_code == 403
    assert not server_main._template_notebook_path(user, template_id).exists()


def test_create_notebook_copies_from_template_and_status() -> None:
    user = "dev"
    template_id = "1779415501591"
    run_id = "f2db947fbbcd41f58fcfab68857ef972"
    _write_template_json(user, template_id)

    run_dir = server_main._user_runs_dir(user) / run_id
    run_dir.mkdir(parents=True, exist_ok=True)

    template_nb_path = server_main._template_notebook_path(user, template_id)
    _write_notebook(
        template_nb_path,
        '# copied from template\nDATA_DIR = r""\nprint(DATA_DIR)',
    )

    server_main.runs[run_id] = server_main.RunRecord(
        pid=1,
        user=user,
        started_at=datetime.now(timezone.utc),
        template_id=template_id,
        run_dir=run_dir,
        name="run",
        status="done",
    )

    created = server_main.create_notebook(run_id, user)
    status = server_main.get_notebook_status(run_id, user)

    assert created["exists"] is True
    assert created["created"] is True
    assert status["exists"] is True
    assert status["jupyter_url"].endswith(f"/{user}/{run_id}/notebook.ipynb")

    run_nb_path = server_main._notebook_path(user, run_id)
    nb = nbformat.read(str(run_nb_path), as_version=4)
    code_cell_source = "\n".join(
        cell.source for cell in nb.cells if cell.cell_type == "code"
    )
    assert f'DATA_DIR = r"{run_dir}"' in code_cell_source


def test_multi_user_contents_manager_rejects_writes() -> None:
    manager = server_main.ReadOnlyContentsManager()

    with pytest.raises(HTTPError) as exc:
        manager.save({}, "notebook.ipynb", "file", {})

    assert exc.value.status_code == 403


def test_save_notebook_to_template_strips_run_specific_data_dir() -> None:
    user = "dev"
    template_id = "1779415501597"
    run_id = "a0c2b1409f674e3396b62f442fa2b25e"
    _write_template_json(user, template_id)

    run_dir = server_main._user_runs_dir(user) / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    run_nb_path = server_main._notebook_path(user, run_id)
    _write_notebook(
        run_nb_path,
        f'DATA_DIR = r"{run_dir / "build"}"\nprint(DATA_DIR)',
    )

    server_main.runs[run_id] = server_main.RunRecord(
        pid=2,
        user=user,
        started_at=datetime.now(timezone.utc),
        template_id=template_id,
        run_dir=run_dir,
        name="run",
        status="done",
    )

    resp = server_main.save_notebook_to_template(run_id, user)
    assert resp["success"] is True

    template_nb_path = server_main._template_notebook_path(user, template_id)
    nb = nbformat.read(str(template_nb_path), as_version=4)
    code_cell_source = "\n".join(
        cell.source for cell in nb.cells if cell.cell_type == "code"
    )
    assert 'DATA_DIR = r""' in code_cell_source


def test_save_notebook_to_template_rejects_run_without_template() -> None:
    user = "dev"
    run_id = "0b1d274c53f54971bd823c595ceb9773"
    run_dir = server_main._user_runs_dir(user) / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    _write_notebook(server_main._notebook_path(user, run_id), 'DATA_DIR = r""')

    server_main.runs[run_id] = server_main.RunRecord(
        pid=3,
        user=user,
        started_at=datetime.now(timezone.utc),
        template_id=None,
        run_dir=run_dir,
        name="run",
        status="done",
    )

    with pytest.raises(HTTPException) as exc:
        server_main.save_notebook_to_template(run_id, user)

    assert exc.value.status_code == 400


def test_start_notebook_server_single_user_uses_jupyterlab(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    class FakeProc:
        pid = 12345

    captured: dict[str, object] = {}

    async def fake_exec(*args, **kwargs):
        captured["args"] = args
        captured["kwargs"] = kwargs
        return FakeProc()

    monkeypatch.delenv("OEDISI_MULTI_USER", raising=False)
    monkeypatch.setattr(server_main.asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr(server_main, "RUNS_DIR", tmp_path / "runs")

    proc = asyncio.run(server_main._start_jupyter())

    assert proc is not None
    assert proc.pid == 12345
    args = captured["args"]
    kwargs = captured["kwargs"]
    assert "jupyterlab" in args
    assert "--IdentityProvider.token=" in args
    assert kwargs["stdout"] is asyncio.subprocess.DEVNULL
    assert kwargs["stderr"] is asyncio.subprocess.DEVNULL


def test_start_notebook_server_multi_user_uses_voila(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    class FakeProc:
        pid = 12346

    captured: dict[str, object] = {}

    async def fake_exec(*args, **kwargs):
        captured["args"] = args
        captured["kwargs"] = kwargs
        return FakeProc()

    monkeypatch.setenv("OEDISI_MULTI_USER", "1")
    monkeypatch.setattr(server_main.asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr(server_main, "RUNS_DIR", tmp_path / "runs")

    proc = asyncio.run(server_main._start_jupyter())

    assert proc is not None
    assert proc.pid == 12346
    args = captured["args"]
    kwargs = captured["kwargs"]
    assert "voila" in args
    assert "--Voila.ip=127.0.0.1" in args
    assert kwargs["stdout"] is asyncio.subprocess.DEVNULL
    assert kwargs["stderr"] is asyncio.subprocess.DEVNULL


def test_notebook_urls_single_user_use_jupyterlab(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OEDISI_MULTI_USER", raising=False)
    assert server_main._jupyter_notebook_url("dev", "run1").startswith(
        "/jupyter/lab/tree/"
    )
    assert server_main._jupyter_template_notebook_url("dev", "t1").startswith(
        "/jupyter/lab/tree/"
    )


def test_notebook_urls_multi_user_use_voila(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OEDISI_MULTI_USER", "1")
    assert server_main._jupyter_notebook_url("alice", "run1").startswith(
        "/voila/render/"
    )
    assert server_main._jupyter_template_notebook_url("alice", "t1").startswith(
        "/voila/render/"
    )


def _new_template_payload(template_id: str) -> dict:
    return {
        "id": template_id,
        "name": "Copy",
        "description": "",
        "nodes": [],
        "edges": [],
    }


def test_create_template_copies_notebook_from_original() -> None:
    user = "dev"
    original_id = "1793933721689"
    _write_template_json(user, original_id)
    _write_notebook(server_main._template_notebook_path(user, original_id), "x = 1")

    server_main.create_template(
        _new_template_payload("1794261184765"), user, original_template_id=original_id
    )

    copied = server_main._template_notebook_path(user, "1794261184765")
    assert copied.exists()
    assert nbformat.read(str(copied), as_version=4).cells[0].source == "x = 1"
    # Original is untouched.
    assert server_main._template_notebook_path(user, original_id).exists()


def test_create_template_without_original_has_no_notebook() -> None:
    user = "dev"
    server_main.create_template(_new_template_payload("1794261184765"), user)
    assert not server_main._template_notebook_path(user, "1794261184765").exists()


def test_create_template_original_without_notebook_is_ok() -> None:
    user = "dev"
    _write_template_json(user, "111")
    server_main.create_template(
        _new_template_payload("222"), user, original_template_id="111"
    )
    assert not server_main._template_notebook_path(user, "222").exists()


def test_create_template_rejects_invalid_original_id() -> None:
    with pytest.raises(HTTPException):
        server_main.create_template(
            _new_template_payload("333"), "dev", original_template_id="../etc"
        )
    assert not server_main._template_path("dev", "333").exists()
