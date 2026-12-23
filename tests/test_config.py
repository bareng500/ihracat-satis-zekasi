"""Yapılandırma yükleme testleri."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from conftest import CONFIG_DIR, PROJECT_ROOT

from export_intel.config import AgentOverride, Settings, load_config


def _write_config(directory: Path, settings: str = "", servers: str = "", workflows: str = "") -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "settings.yaml").write_text(settings, encoding="utf-8")
    (directory / "mcp_servers.yaml").write_text(servers, encoding="utf-8")
    (directory / "workflows.yaml").write_text(workflows, encoding="utf-8")
    return directory


def test_project_config_loads() -> None:
    config = load_config(CONFIG_DIR)
    settings = config.settings
    assert config.config_dir == CONFIG_DIR.resolve()
    assert settings.company.name == "Örnek İhracat A.Ş."
    assert settings.language == "Türkçe"
    assert settings.data_dir == (PROJECT_ROOT / "data").resolve()
    assert settings.reports_dir == (PROJECT_ROOT / "reports").resolve()
    assert settings.llm.default_model == "claude-opus-5-5"
    assert settings.orchestrator_model == "claude-opus-5-5"
    assert settings.agent_override("executive_summary").max_tool_iterations == 10
    assert settings.agent_override("sales_forecast").effort == "high"
    assert settings.privacy.redact_contact_details is True
    assert len(config.mcp_servers) == 10
    assert all(server.command == sys.executable for server in config.mcp_servers.values())
    assert config.workflows["monthly_review"].synthesizer == "executive_summary"


def test_path_overrides(tmp_path: Path) -> None:
    absolute = tmp_path / "veri"
    config = load_config(CONFIG_DIR, data_dir=absolute, reports_dir="raporlar")
    assert config.settings.data_dir == absolute.resolve()
    # Göreli yollar proje köküne (config dizininin bir üstü) göre çözülür.
    assert config.settings.reports_dir == (PROJECT_ROOT / "raporlar").resolve()


def test_minimal_config_uses_defaults(tmp_path: Path) -> None:
    config_dir = _write_config(tmp_path / "config", servers="servers:\n", workflows="")
    config = load_config(config_dir)
    assert config.settings == Settings(data_dir=config.settings.data_dir, reports_dir=config.settings.reports_dir)
    assert config.settings.data_dir == (tmp_path / "data").resolve()
    assert config.mcp_servers == {}
    assert config.workflows == {}


def test_python_placeholder_and_server_defaults(tmp_path: Path) -> None:
    config_dir = _write_config(
        tmp_path / "config",
        servers=(
            "servers:\n"
            "  ozel:\n"
            "    command: '${PYTHON}'\n"
            "    args: ['-m', 'paket', '--python=${PYTHON}']\n"
            "  uzak:\n"
            "    transport: http\n"
            "    url: http://localhost:8101/mcp\n"
            "    enabled: false\n"
        ),
        workflows=(
            "workflows:\n"
            "  deneme:\n"
            "    title: Deneme\n"
            "    steps:\n"
            "      - agent: sales_performance\n"
            "        task: Özel görev\n"
            "    synthesizer: null\n"
        ),
    )
    config = load_config(config_dir)
    custom = config.mcp_servers["ozel"]
    assert custom.name == "ozel"
    assert custom.command == sys.executable
    assert custom.args == ["-m", "paket", f"--python={sys.executable}"]
    assert custom.pass_data_paths is True
    remote = config.mcp_servers["uzak"]
    assert remote.transport == "http" and remote.enabled is False and remote.command is None
    workflow = config.workflows["deneme"]
    assert workflow.synthesizer is None
    assert workflow.steps[0].task == "Özel görev"


def test_missing_file_raises(tmp_path: Path) -> None:
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    with pytest.raises(FileNotFoundError, match="settings.yaml"):
        load_config(config_dir)


def test_non_mapping_yaml_raises(tmp_path: Path) -> None:
    config_dir = _write_config(tmp_path / "config", settings="- a\n- b\n")
    with pytest.raises(ValueError, match="YAML nesnesi"):
        load_config(config_dir)


def test_invalid_values_raise(tmp_path: Path) -> None:
    config_dir = _write_config(tmp_path / "config", settings="orchestrator:\n  max_parallel_agents: 0\n")
    with pytest.raises(ValueError, match="max_parallel_agents"):
        load_config(config_dir)
    config_dir = _write_config(tmp_path / "config2", settings="llm:\n  default_effort: extreme\n")
    with pytest.raises(ValueError, match="default_effort"):
        load_config(config_dir)


def test_settings_helpers() -> None:
    settings = Settings(agents={"x": AgentOverride(model="claude-sonnet-5-5")})
    assert settings.agent_override("x").model == "claude-sonnet-5-5"
    assert settings.agent_override("tanımsız") == AgentOverride()
    settings.orchestrator.model = "claude-fable-5-2"
    assert settings.orchestrator_model == "claude-fable-5-2"


def test_bearer_token_file_is_resolved_against_the_project_root(tmp_path: Path) -> None:
    config_dir = _write_config(
        tmp_path / "config",
        servers="servers:\n  uzak:\n    transport: http\n    url: https://mcp.example.com/mcp\n"
        "    bearer_token_file: gizli/erp.token\n",
    )
    server = load_config(config_dir).mcp_servers["uzak"]
    assert server.bearer_token_file == str((tmp_path / "gizli" / "erp.token").resolve())
    assert server.allow_insecure_http is False
