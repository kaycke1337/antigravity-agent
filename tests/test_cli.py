from __future__ import annotations

from pathlib import Path

from antigravity_harness.cli import build_parser, common_ls_args, read_prompt, resolve_paths

LS_RELATIVE = Path("resources/app/extensions/antigravity/bin/language_server_linux_x64")


def parse(argv: list[str]):
    return build_parser().parse_args(argv)


def clear_antigravity_env(monkeypatch):
    monkeypatch.delenv("ANTIGRAVITY_HOME", raising=False)
    monkeypatch.delenv("ANTIGRAVITY_ROOT", raising=False)
    monkeypatch.delenv("ANTIGRAVITY_DIR", raising=False)
    monkeypatch.delenv("ANTIGRAVITY_LS", raising=False)


def test_language_server_path_from_configured_root(monkeypatch, tmp_path):
    clear_antigravity_env(monkeypatch)
    root = tmp_path / "antigravity-install"
    language_server = root / LS_RELATIVE
    language_server.parent.mkdir(parents=True)
    language_server.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setenv("ANTIGRAVITY_ROOT", str(root))

    paths = resolve_paths()

    assert paths.home == root
    assert paths.language_server == language_server
    assert paths.source == "ANTIGRAVITY_ROOT"


def test_language_server_override(monkeypatch, tmp_path):
    clear_antigravity_env(monkeypatch)
    language_server = tmp_path / "CustomAntigravity" / LS_RELATIVE
    language_server.parent.mkdir(parents=True)
    language_server.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setenv("ANTIGRAVITY_LS", str(language_server))

    paths = resolve_paths()

    assert paths.home == tmp_path / "CustomAntigravity"
    assert paths.language_server == language_server
    assert paths.source == "ANTIGRAVITY_LS"


def test_language_server_path_from_antigravity_on_path(monkeypatch, tmp_path):
    clear_antigravity_env(monkeypatch)
    root = tmp_path / "Antigravity"
    language_server = root / LS_RELATIVE
    executable = root / "bin" / "antigravity"
    language_server.parent.mkdir(parents=True)
    executable.parent.mkdir(parents=True)
    language_server.write_text("#!/bin/sh\n", encoding="utf-8")
    executable.write_text("#!/bin/sh\n", encoding="utf-8")
    executable.chmod(0o755)
    monkeypatch.setenv("PATH", str(executable.parent))

    paths = resolve_paths()

    assert paths.home == root
    assert paths.language_server == language_server
    assert paths.source == "PATH:antigravity"


def test_fallback_language_server_path(monkeypatch):
    clear_antigravity_env(monkeypatch)
    monkeypatch.setenv("PATH", "")

    paths = resolve_paths()
    expected_home = Path.home() / "Antigravity"

    assert paths.home == expected_home
    assert paths.language_server == expected_home / LS_RELATIVE


def test_common_args_include_conversation_and_permissions():
    args = parse(
        [
            "ask",
            "--conversation",
            "abc",
            "--continue",
            "--dangerously-skip-permissions",
            "--model-api-client-type",
            "gemini",
            "hi",
        ]
    )

    result = common_ls_args(args)

    assert "-conversation" in result
    assert "abc" in result
    assert "-continue" in result
    assert "-dangerously-skip-permissions" in result
    assert result[result.index("-model_api_client_type") + 1] == "gemini"


def test_prompt_is_joined_from_words():
    args = parse(["ask", "hello", "world"])

    assert read_prompt(args) == "hello world"
