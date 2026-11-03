from pathlib import Path

from temporal_memory.providers.config import load_env_settings, load_settings


def template():
    return load_settings(Path(__file__).resolve().parents[1] / "configs/phase3.example.json")


def test_env_file_resolves_endpoints_and_keeps_credentials_out_of_reports(tmp_path, monkeypatch):
    for name in ("TEMPORAL_MEMORY_QWEN_API_KEY", "TEMPORAL_MEMORY_BGE_API_KEY", "TEMPORAL_MEMORY_QWEN_BASE_URL"):
        monkeypatch.delenv(name, raising=False)
    path = tmp_path / ".env"
    path.write_text(
        'TEMPORAL_MEMORY_QWEN_BASE_URL=http://127.0.0.1:9000/v1\n'
        'TEMPORAL_MEMORY_QWEN_API_KEY="private-fixture-$VALUE"\n'
        'TEMPORAL_MEMORY_BGE_API_KEY=second-private-fixture\n'
        'TEMPORAL_MEMORY_BGE_MODEL=BAAI/bge-m3\n'
        'TEMPORAL_MEMORY_ENABLE_THINKING=false\n', encoding="utf-8",
    )
    config = load_env_settings(path, template())
    assert config.chat.base_url == "http://127.0.0.1:9000/v1"
    assert config.query_instruction is None
    assert config.generation.enable_thinking is False
    assert config.chat.http_settings().api_key.get_secret_value() == "private-fixture-$VALUE"
    assert "private-fixture" not in config.model_dump_json()
    assert "second-private-fixture" not in repr(config)
    assert "TEMPORAL_MEMORY_QWEN_API_KEY" in config.model_dump_json()


def test_explicit_process_environment_takes_precedence(tmp_path, monkeypatch):
    path = tmp_path / ".env"
    path.write_text("TEMPORAL_MEMORY_QWEN_MODEL=file-model\n", encoding="utf-8")
    monkeypatch.setenv("TEMPORAL_MEMORY_QWEN_MODEL", "shell-model")
    assert load_env_settings(path, template()).chat.model_id == "shell-model"


def test_provider_timeout_override_preserves_common_fallback(tmp_path, monkeypatch):
    for name in ('TIMEOUT_SECONDS', 'QWEN_TIMEOUT_SECONDS', 'BGE_TIMEOUT_SECONDS'):
        monkeypatch.delenv('TEMPORAL_MEMORY_' + name, raising=False)
    path = tmp_path / '.env'
    path.write_text('TEMPORAL_MEMORY_TIMEOUT_SECONDS=30\nTEMPORAL_MEMORY_QWEN_TIMEOUT_SECONDS=60\n', encoding='utf-8')
    config = load_env_settings(path, template())
    assert config.chat.timeout_seconds == 60
    assert config.embedding.timeout_seconds == 30
