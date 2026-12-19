"""No listener, client, screenshots, network or game assets required."""

import pytest

from backend import prepare_data as setup


def test_requires_affirmative_flag(monkeypatch):
    monkeypatch.setattr(setup, "prepare", lambda **kw: pytest.fail("unexpected network access"))
    with pytest.raises(SystemExit) as exc:
        setup.main([])
    assert exc.value.code == 2


def test_reuse_cache_without_download(tmp_path, monkeypatch):
    db = tmp_path / "cache/db.json"
    db.parent.mkdir()
    db.write_text("{}")
    monkeypatch.setattr(setup, "load_db", lambda file: {"patch": "demo", "seq": 1})
    monkeypatch.setattr(setup, "sync", lambda _: pytest.fail("unexpected sync"))
    monkeypatch.setattr(setup, "cache_assets", lambda *a, **k: pytest.fail("unexpected icons"))
    assert setup.prepare(db, icons=False)
    assert (tmp_path / "assets").is_dir()


def test_icons_may_fail_independently(tmp_path, monkeypatch):
    db = tmp_path / "cache/db.json"

    def sync(file, *, progress):
        file.parent.mkdir()
        file.write_text("{}")
        return {"patch": "demo", "seq": 1}

    def icons(data, folder, *, progress):
        assert folder == tmp_path / "assets"
        return (4, 5)

    monkeypatch.setattr(setup, "sync", sync)
    monkeypatch.setattr(setup, "cache_assets", icons)
    assert not setup.prepare(db, icons=True)
    assert db.exists()


def test_cli_network_errors_keep_private_details_private(monkeypatch, capsys):
    def failed(**kwargs):
        raise OSError("private local path")

    monkeypatch.setattr(setup, "prepare", failed)
    assert setup.main(["--accept-data-terms"]) == 1
    assert "private" not in capsys.readouterr().err
    monkeypatch.setattr(setup, "prepare", lambda **kw: False)
    assert setup.main(["--accept-data-terms"]) == 2
