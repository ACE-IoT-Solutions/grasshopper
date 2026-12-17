"""Persistent storage and pre-removal migration must preserve scan evidence."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from Grasshopper.grasshopper.data_paths import (
    legacy_data_dir, migrate_legacy_data, prepare_data_dir, resolve_data_dir,
)


def test_storage_precedence(monkeypatch, tmp_path):
    monkeypatch.setenv("VOLTTRON_HOME", str(tmp_path / "volttron"))
    monkeypatch.delenv("GRASSHOPPER_DATA_DIR", raising=False)
    assert resolve_data_dir() == tmp_path / "volttron" / "grasshopper-data"
    monkeypatch.setenv("GRASSHOPPER_DATA_DIR", str(tmp_path / "sentinel"))
    assert resolve_data_dir() == tmp_path / "sentinel"
    assert resolve_data_dir(str(tmp_path / "custom")) == tmp_path / "custom"


def test_migration_is_idempotent_and_keeps_conflicting_versions(tmp_path):
    source, target = tmp_path / "legacy", tmp_path / "persistent"
    (source / "ttl").mkdir(parents=True)
    target.mkdir()
    (source / "ttl" / "scan.ttl").write_text("scan evidence")
    (source / "device_config.json").write_text('{"bbmd_devices":["192.0.2.1"]}')
    (target / "device_config.json").write_text('{"bbmd_devices":[]}')
    assert migrate_legacy_data(source, target) == 2
    assert (target / "ttl" / "scan.ttl").read_text() == "scan evidence"
    assert (target / "device_config.json").read_text() == '{"bbmd_devices":[]}'
    archives = list((target / "legacy-imports").rglob("device_config.json"))
    assert len(archives) == 1
    assert archives[0].read_bytes() == (source / "device_config.json").read_bytes()
    assert migrate_legacy_data(source, target) == 0
    assert (source / "ttl" / "scan.ttl").exists()


def test_legacy_storage_is_initialized_during_configuration(agent_module, tmp_path):
    source = legacy_data_dir(tmp_path)
    (source / "ttl").mkdir(parents=True)
    settings = {"bbmd_devices": ["192.0.2.1"], "subnets": ["192.0.2.0/24"]}
    (source / "device_config.json").write_text(json.dumps(settings))
    (source / "ttl" / "scan.ttl").write_text("history")
    agent = agent_module.Grasshopper()
    agent.configure("config", "NEW", {})
    root = tmp_path / "volttron-home" / "grasshopper-data"
    assert agent.agent_data_path == str(root)
    assert json.loads((root / "device_config.json").read_text()) == settings
    assert (root / "ttl" / "scan.ttl").read_text() == "history"
    for directory in ("ttl", "network_config", "compare"):
        assert (root / directory).is_dir()
    agent.post_configure()
    assert agent.agent_data_path == str(root)
    assert json.loads((root / "device_config.json").read_text()) == settings


def test_config_store_can_select_storage_before_starting_server(agent_module, tmp_path, monkeypatch):
    agent = agent_module.Grasshopper()
    selected = tmp_path / "sentinel-persistence"
    default_path = tmp_path / "volttron-home" / "grasshopper-data"
    assert not default_path.exists()
    paths = []
    def start_server():
        paths.append(agent.agent_data_path)
        assert (selected / "device_config.json").exists()
    monkeypatch.setattr(agent, "configure_server_and_start", start_server)
    agent.configure("config", "NEW", {"data_dir": str(selected), "webapp_settings": {"enabled": True}})
    assert paths == [str(selected)]
    agent.post_configure()
    assert agent.agent_data_path == str(selected)
    assert not default_path.exists()


def test_factory_forwards_configured_storage(agent_module, tmp_path, monkeypatch):
    destination = str(tmp_path / "sentinel")
    monkeypatch.setattr(agent_module.utils, "load_config", lambda _: {"data_dir": destination})
    agent = agent_module.grasshopper("unused-config-path")
    assert agent.agent_data_path == destination


def test_migration_failure_keeps_original_data(tmp_path, monkeypatch):
    source = tmp_path / "legacy"
    source.mkdir()
    (source / "scan.ttl").write_text("evidence")
    def fail(*args):
        raise OSError("simulated copy failure")
    monkeypatch.setattr("Grasshopper.grasshopper.data_paths._copy_file", fail)
    with pytest.raises(OSError, match="simulated copy failure"):
        prepare_data_dir(tmp_path / "persistent", source)
    assert (source / "scan.ttl").read_text() == "evidence"


def test_migration_rejects_nested_paths_and_symlinks(tmp_path):
    source = tmp_path / "legacy"
    source.mkdir()
    with pytest.raises(ValueError, match="contain each other"):
        migrate_legacy_data(source, source / "persistent")
    (source / "link").symlink_to(tmp_path)
    with pytest.raises(ValueError, match="symlink"):
        migrate_legacy_data(source, tmp_path / "persistent")


def test_migrate_before_removal_cli_preserves_data_after_agent_is_deleted(tmp_path, monkeypatch):
    root = Path(__file__).resolve().parents[2]
    monkeypatch.setenv("PYTHONPATH", str(root))
    monkeypatch.setenv("VOLTTRON_HOME", str(tmp_path / "volttron"))
    monkeypatch.delenv("GRASSHOPPER_DATA_DIR", raising=False)
    source = tmp_path / "old-agent" / "old-agent.agent-data"
    (source / "ttl").mkdir(parents=True)
    (source / "ttl" / "scan.ttl").write_text("evidence")
    result = subprocess.run([
        sys.executable, "-m", "Grasshopper.grasshopper.data_paths", "--legacy-dir", str(source),
    ], cwd=tmp_path, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    shutil.rmtree(source.parent)  # Simulate uninstall only after migration succeeds.
    assert (tmp_path / "volttron" / "grasshopper-data" / "ttl" / "scan.ttl").read_text() == "evidence"


def test_migration_does_not_resurrect_uploaded_scans_but_imports_new_data(tmp_path):
    source, target = tmp_path / "legacy", tmp_path / "persistent"
    (source / "ttl").mkdir(parents=True)
    (source / "ttl" / "old.ttl").write_text("old scan")
    migrate_legacy_data(source, target)
    (target / "ttl" / "old.ttl").unlink()
    assert migrate_legacy_data(source, target) == 0
    assert not (target / "ttl" / "old.ttl").exists()
    (source / "ttl" / "new.ttl").write_text("new scan")
    migrate_legacy_data(source, target)
    assert (target / "ttl" / "new.ttl").read_text() == "new scan"
    assert not (target / "ttl" / "old.ttl").exists()


def test_server_exposes_runtime_path_in_application_state(agent_module, tmp_path, monkeypatch):
    from unittest.mock import MagicMock
    agent = agent_module.Grasshopper(data_dir=str(tmp_path / "storage"))
    monkeypatch.setattr(agent_module.uvicorn, "Server", MagicMock())
    monkeypatch.setattr(agent_module, "Process", MagicMock())
    assert agent._start_server("127.0.0.1", 5000) == 0
    assert agent.app.state.agent_data_path == str(tmp_path / "storage")
    assert agent.app.state.config.ENV == "development"
    for queue in (agent.app.state.task_queue, agent.app.state.processing_task_queue, agent.app.state.finished_task_queue):
        queue.close()


def test_failed_config_migration_does_not_start_server_or_scans(agent_module, tmp_path, monkeypatch):
    from unittest.mock import MagicMock
    source = legacy_data_dir(tmp_path)
    source.mkdir()
    (source / "device_config.json").write_text('{"bbmd_devices":["192.0.2.1"]}')
    agent = agent_module.Grasshopper()
    original_path = agent.agent_data_path
    server = MagicMock()
    monkeypatch.setattr(agent, "configure_server_and_start", server)
    def fail(*args):
        raise OSError("simulated copy failure")
    monkeypatch.setattr("Grasshopper.grasshopper.data_paths._copy_file", fail)
    agent.configure("config", "NEW", {
        "data_dir": str(tmp_path / "persistent"), "webapp_settings": {"enabled": True},
    })
    server.assert_not_called()
    agent.core.periodic.assert_not_called()
    assert agent.agent_data_path == original_path
    assert (source / "device_config.json").exists()
