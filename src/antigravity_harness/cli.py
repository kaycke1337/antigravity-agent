from __future__ import annotations

import argparse
import json
import os
import queue
import readline
import shutil
import signal
import subprocess
import sys
import textwrap
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence


DEFAULT_HOME_NAME = "Antigravity"
DEFAULT_RELATIVE_LS = Path("resources/app/extensions/antigravity/bin/language_server_linux_x64")
ANTIGRAVITY_HOME_ENV = ("ANTIGRAVITY_HOME", "ANTIGRAVITY_ROOT", "ANTIGRAVITY_DIR")
ANTIGRAVITY_BINARIES = ("antigravity", "Antigravity")
DEFAULT_KIT_DIR = Path(".agent")
DEFAULT_HISTORY = Path.home() / ".antigravity-harness-history"
DEFAULT_USER_MCP_CONFIG = Path.home() / ".gemini" / "antigravity" / "mcp_config.json"


class UI:
    reset = "\033[0m"
    bold = "\033[1m"
    dim = "\033[2m"
    cyan = "\033[36m"
    green = "\033[32m"
    yellow = "\033[33m"
    red = "\033[31m"
    magenta = "\033[35m"

    def __init__(self, enabled: bool = True) -> None:
        self.enabled = enabled and sys.stdout.isatty()

    def style(self, text: str, *styles: str) -> str:
        if not self.enabled:
            return text
        return "".join(styles) + text + self.reset

    def header(self, title: str, subtitle: str | None = None) -> None:
        line = f" {title} "
        if not self.enabled:
            print("+" + line.center(58, "-") + "+")
            if subtitle:
                for wrapped in textwrap.wrap(subtitle, 56) or [""]:
                    print("| " + wrapped.ljust(56) + " |")
            print("+" + "-" * 58 + "+")
            return
        print(self.style("╭" + line.center(58, "─") + "╮", self.cyan, self.bold))
        if subtitle:
            for wrapped in textwrap.wrap(subtitle, 56) or [""]:
                print(self.style("│ ", self.cyan) + wrapped.ljust(56) + self.style(" │", self.cyan))
        print(self.style("╰" + "─" * 58 + "╯", self.cyan, self.bold))

    def note(self, text: str) -> None:
        print(self.style("* ", self.green) + text)

    def warn(self, text: str) -> None:
        print(self.style("! ", self.yellow) + text)

    def error(self, text: str) -> None:
        print(self.style("x ", self.red) + text)


@dataclass(frozen=True)
class AntigravityPaths:
    home: Path
    language_server: Path
    source: str


@dataclass(frozen=True)
class ContextBundle:
    system_prompt: str
    skills: dict[str, str]
    mcp_config_path: Path | None

    def render_for_prompt(self, user_prompt: str) -> str:
        sections: list[str] = []
        if self.system_prompt:
            sections.append(f"<system-prompt>\n{self.system_prompt.strip()}\n</system-prompt>")
        if self.skills:
            skill_blocks = []
            for name, body in self.skills.items():
                skill_blocks.append(f"<skill name=\"{name}\">\n{body.strip()}\n</skill>")
            sections.append("<skills>\n" + "\n\n".join(skill_blocks) + "\n</skills>")
        if self.mcp_config_path:
            sections.append(
                "<mcp>\n"
                f"Use MCP servers configured at: {self.mcp_config_path}\n"
                "If MCP tools are available in this runtime, prefer them when relevant.\n"
                "</mcp>"
            )
        sections.append(f"<user-message>\n{user_prompt.strip()}\n</user-message>")
        return "\n\n".join(sections)


def language_server_in(root: Path) -> Path:
    return root.expanduser() / DEFAULT_RELATIVE_LS


def unique_paths(paths: Iterable[Path]) -> list[Path]:
    result: list[Path] = []
    seen: set[Path] = set()
    for path in paths:
        expanded = path.expanduser()
        key = expanded.resolve(strict=False)
        if key not in seen:
            seen.add(key)
            result.append(expanded)
    return result


def executable_install_roots(executable: Path) -> list[Path]:
    path = executable.expanduser().resolve(strict=False)
    candidates = [path.parent]
    if path.parent.name == "bin":
        candidates.append(path.parent.parent)
    candidates.extend(path.parents)
    return [candidate for candidate in unique_paths(candidates) if language_server_in(candidate).exists()]


def configured_install_roots() -> list[tuple[Path, str]]:
    candidates: list[tuple[Path, str]] = []
    for name in ANTIGRAVITY_HOME_ENV:
        value = os.environ.get(name)
        if value:
            candidates.append((Path(value), name))
    return candidates


def path_install_roots() -> list[tuple[Path, str]]:
    candidates: list[tuple[Path, str]] = []
    for binary in ANTIGRAVITY_BINARIES:
        executable = shutil.which(binary)
        if not executable:
            continue
        for root in executable_install_roots(Path(executable)):
            candidates.append((root, f"PATH:{binary}"))
    return candidates


def common_install_roots() -> list[tuple[Path, str]]:
    home = Path.home()
    roots = [
        home / DEFAULT_HOME_NAME,
        home / ".local" / "share" / DEFAULT_HOME_NAME,
        home / ".local" / "opt" / DEFAULT_HOME_NAME,
        home / "Applications" / DEFAULT_HOME_NAME,
        Path("/opt") / DEFAULT_HOME_NAME,
        Path("/opt") / DEFAULT_HOME_NAME.lower(),
        Path("/usr/local") / DEFAULT_HOME_NAME,
        Path("/usr/local") / DEFAULT_HOME_NAME.lower(),
        Path("/usr/share") / DEFAULT_HOME_NAME.lower(),
    ]
    return [(root, "common-location") for root in roots]


def resolve_home_from_language_server(language_server: Path) -> Path:
    resolved = language_server.expanduser().resolve(strict=False)
    relative_parts = DEFAULT_RELATIVE_LS.parts
    parts = resolved.parts
    if len(parts) >= len(relative_parts) and tuple(parts[-len(relative_parts) :]) == relative_parts:
        return Path(*parts[: -len(relative_parts)])
    return resolved.parent


def resolve_paths() -> AntigravityPaths:
    ls_override = os.environ.get("ANTIGRAVITY_LS")
    if ls_override:
        language_server = Path(ls_override).expanduser()
        return AntigravityPaths(
            home=resolve_home_from_language_server(language_server),
            language_server=language_server,
            source="ANTIGRAVITY_LS",
        )

    candidates = [*configured_install_roots(), *path_install_roots(), *common_install_roots()]
    fallback = (Path.home() / DEFAULT_HOME_NAME, "fallback")

    for root, source in unique_root_candidates(candidates):
        language_server = language_server_in(root)
        if language_server.exists():
            return AntigravityPaths(home=root.expanduser(), language_server=language_server, source=source)

    root, source = unique_root_candidates([*candidates, fallback])[0]
    return AntigravityPaths(home=root.expanduser(), language_server=language_server_in(root), source=source)


def unique_root_candidates(candidates: Iterable[tuple[Path, str]]) -> list[tuple[Path, str]]:
    result: list[tuple[Path, str]] = []
    seen: set[Path] = set()
    for root, source in candidates:
        expanded = root.expanduser()
        key = expanded.resolve(strict=False)
        if key not in seen:
            seen.add(key)
            result.append((expanded, source))
    return result


def kit_dir(args: argparse.Namespace) -> Path:
    return Path(args.kit_dir).expanduser().resolve()


def skills_dirs(args: argparse.Namespace) -> list[Path]:
    explicit = [Path(value).expanduser().resolve() for value in getattr(args, "skills_dir", [])]
    defaults = [
        kit_dir(args) / "skills",
        kit_dir(args) / "agents",
        kit_dir(args) / "workflows",
        workspace_cwd(args) / ".agent" / "skills",
        workspace_cwd(args) / ".agents" / "skills",
    ]
    result: list[Path] = []
    for path in [*explicit, *defaults]:
        if path not in result and path.exists():
            result.append(path)
    return result


def skill_name_from_file(path: Path) -> str:
    return path.parent.name if path.name == "SKILL.md" else path.stem


def discover_skills(args: argparse.Namespace) -> dict[str, Path]:
    found: dict[str, Path] = {}
    for directory in skills_dirs(args):
        for path in sorted(directory.glob("*.md")):
            if not path.name.startswith("."):
                found.setdefault(skill_name_from_file(path), path)
        for path in sorted(directory.glob("*/SKILL.md")):
            found.setdefault(skill_name_from_file(path), path)
    return found


def read_text_file(path: Path) -> str:
    return path.expanduser().read_text(encoding="utf-8")


def selected_skill_bodies(args: argparse.Namespace) -> dict[str, str]:
    available = discover_skills(args)
    selected: dict[str, str] = {}
    for name in getattr(args, "skill", []) or []:
        path = available.get(name)
        if path is None:
            raise SystemExit(f"Skill not found: {name}. Run `agy-agent skills list`.")
        selected[name] = read_text_file(path)
    return selected


def load_system_prompt(args: argparse.Namespace) -> str:
    parts: list[str] = []
    if getattr(args, "system_file", ""):
        parts.append(read_text_file(Path(args.system_file)))
    if getattr(args, "system", ""):
        parts.append(args.system)
    return "\n\n".join(part.strip() for part in parts if part.strip())


def strip_json_comments(text: str) -> str:
    lines = []
    for line in text.splitlines():
        quote = False
        escaped = False
        cut_at = len(line)
        for idx, char in enumerate(line):
            if escaped:
                escaped = False
                continue
            if char == "\\":
                escaped = True
                continue
            if char == '"':
                quote = not quote
                continue
            if not quote and line[idx : idx + 2] == "//":
                cut_at = idx
                break
        lines.append(line[:cut_at])
    return "\n".join(lines)


def resolve_mcp_config(args: argparse.Namespace) -> Path | None:
    path = getattr(args, "mcp_config", "")
    if path:
        return Path(path).expanduser().resolve()
    default = DEFAULT_USER_MCP_CONFIG
    return default if default.exists() else None


def build_context(args: argparse.Namespace) -> ContextBundle:
    return ContextBundle(
        system_prompt=load_system_prompt(args),
        skills=selected_skill_bodies(args),
        mcp_config_path=resolve_mcp_config(args),
    )


def common_ls_args(args: argparse.Namespace) -> list[str]:
    result: list[str] = [
        "-gemini_dir",
        args.gemini_dir,
        "-app_data_dir",
        args.app_data_dir,
        "-override_ide_name",
        args.ide_name,
    ]

    if args.workspace_id:
        result.extend(["-workspace_id", args.workspace_id])
    if args.conversation:
        result.extend(["-conversation", args.conversation])
    if args.conversation_path:
        result.extend(["-conversation_path", str(Path(args.conversation_path).expanduser())])
    if args.continue_chat:
        result.append("-continue")
    if args.dangerously_skip_permissions:
        result.append("-dangerously-skip-permissions")
    if args.model_api_client_type:
        result.extend(["-model_api_client_type", args.model_api_client_type])
    if args.api_server_url:
        result.extend(["-api_server_url", args.api_server_url])
    if args.inference_api_server_url:
        result.extend(["-inference_api_server_url", args.inference_api_server_url])

    return result


def workspace_cwd(args: argparse.Namespace) -> Path:
    return Path(args.workspace).expanduser().resolve()


def ls_command(args: argparse.Namespace, extra: Iterable[str]) -> list[str]:
    paths = resolve_paths()
    return [str(paths.language_server), *common_ls_args(args), *extra]


def run_ls(args: argparse.Namespace, extra: Iterable[str]) -> int:
    cmd = ls_command(args, extra)
    return subprocess.call(cmd, cwd=workspace_cwd(args))


def read_prompt(args: argparse.Namespace) -> str:
    if args.prompt:
        return " ".join(args.prompt)
    if not sys.stdin.isatty():
        return sys.stdin.read().strip()
    raise SystemExit("Pass a prompt or send text via stdin.")


def ask(args: argparse.Namespace) -> int:
    prompt = build_context(args).render_for_prompt(read_prompt(args))
    return run_ls(args, ["-cli", "-print", prompt])


def repl(args: argparse.Namespace) -> int:
    return run_ls(args, ["-cli", "-agent_mode"])


def attach(args: argparse.Namespace) -> int:
    cmd = ls_command(args, ["-cli", "-agent_mode"])
    os.chdir(workspace_cwd(args))
    os.execvpe(cmd[0], cmd, os.environ.copy())
    return 127


class AgentModeProcess:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.process: subprocess.Popen[str] | None = None
        self.events: queue.Queue[str | None] = queue.Queue()

    def start(self) -> None:
        cmd = ls_command(self.args, ["-cli", "-agent_mode"])
        self.process = subprocess.Popen(
            cmd,
            cwd=workspace_cwd(self.args),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
        thread = threading.Thread(target=self._read_output, daemon=True)
        thread.start()

    def _read_output(self) -> None:
        assert self.process is not None
        assert self.process.stdout is not None
        try:
            for line in self.process.stdout:
                self.events.put(line)
        finally:
            self.events.put(None)

    def send(self, text: str) -> None:
        if self.process is None or self.process.stdin is None:
            raise RuntimeError("agent process is not running")
        self.process.stdin.write(text.rstrip("\n") + "\n")
        self.process.stdin.flush()

    def poll(self) -> int | None:
        if self.process is None:
            return None
        return self.process.poll()

    def terminate(self) -> None:
        if self.process is None or self.process.poll() is not None:
            return
        self.process.terminate()
        try:
            self.process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            self.process.kill()


def drain_events(agent: AgentModeProcess) -> bool:
    alive = True
    while True:
        try:
            event = agent.events.get_nowait()
        except queue.Empty:
            break
        if event is None:
            alive = False
            continue
        print(event, end="" if event.endswith("\n") else "\n")
    return alive


def models_prompt() -> str:
    return (
        "List the Antigravity models available to this authenticated account. "
        "Include model IDs, display names, availability/status, quota or premium markers when visible, "
        "and which one is currently selected. If the model API cannot be queried from this environment, "
        "say exactly what is missing and do not invent model names."
    )


def quota_prompt() -> str:
    return (
        "Show the current Antigravity usage and quota state for this authenticated account. "
        "Include remaining quota, reset time, rate-limit state, relevant plan/tier information, "
        "and any per-model quota details visible to the language server. If quota cannot be queried "
        "from this environment, say exactly what is missing and do not invent numbers."
    )


def send_contextual_prompt(agent: AgentModeProcess, context: ContextBundle, prompt: str) -> None:
    agent.send(context.render_for_prompt(prompt))


def chat(args: argparse.Namespace) -> int:
    ui = UI(not args.no_color)
    context = build_context(args)
    history_file = DEFAULT_HISTORY
    try:
        readline.read_history_file(history_file)
    except (FileNotFoundError, OSError):
        pass

    agent = AgentModeProcess(args)
    agent.start()

    ui.header("Antigravity Agent", f"workspace: {workspace_cwd(args)}")
    ui.note("Use /help for commands, /exit to quit.")
    if context.system_prompt:
        ui.note("System prompt loaded.")
    if context.skills:
        ui.note("Active skills: " + ", ".join(context.skills))
    if context.mcp_config_path:
        ui.note(f"MCP config: {context.mcp_config_path}")
    ui.warn("If the server does not respond, run /doctor and confirm IDE login.")

    stopping = False

    def stop(_signum: int, _frame: object) -> None:
        nonlocal stopping
        stopping = True
        agent.terminate()

    old_sigint = signal.signal(signal.SIGINT, stop)
    try:
        while not stopping:
            drain_events(agent)
            if agent.poll() is not None:
                drain_events(agent)
                return agent.poll() or 0

            try:
                line = input(ui.style("agy", ui.cyan, ui.bold) + ui.style(" > ", ui.dim)).strip()
            except EOFError:
                print()
                break
            except KeyboardInterrupt:
                print()
                break

            if not line:
                continue
            if line in {"/exit", "/quit", "exit", "quit"}:
                break
            if line == "/help":
                print("Commands:")
                print("  /help              show this help")
                print("  /status            show active context")
                print("  /skills            list available skills")
                print("  /skill add <name>  activate a skill for this session")
                print("  /skill clear       clear active skills")
                print("  /system            print the active system prompt")
                print("  /system <text>     replace the session system prompt")
                print("  /models            ask the agent for available models")
                print("  /quota             ask the agent for quota and limits")
                print("  /mcp               show active MCP config")
                print("  /doctor            validate local installation")
                print("  /attach            enter native agent_mode")
                print("  /exit              quit")
                continue
            if line == "/status":
                print(f"Workspace: {workspace_cwd(args)}")
                print(f"System: {'active' if context.system_prompt else 'empty'}")
                print("Skills: " + (", ".join(context.skills) if context.skills else "none"))
                print(f"MCP: {context.mcp_config_path or 'not configured'}")
                continue
            if line == "/skills":
                for name in discover_skills(args):
                    marker = "*" if name in context.skills else " "
                    print(f"{marker} {name}")
                continue
            if line.startswith("/skill add "):
                name = line.removeprefix("/skill add ").strip()
                available = discover_skills(args)
                if name not in available:
                    ui.error(f"Skill not found: {name}")
                    continue
                context.skills[name] = read_text_file(available[name])
                ui.note(f"Skill active: {name}")
                continue
            if line == "/skill clear":
                context.skills.clear()
                ui.note("Skills cleared.")
                continue
            if line == "/system":
                print(context.system_prompt or "(empty)")
                continue
            if line.startswith("/system "):
                context = ContextBundle(
                    system_prompt=line.removeprefix("/system ").strip(),
                    skills=context.skills,
                    mcp_config_path=context.mcp_config_path,
                )
                ui.note("System prompt updated.")
                continue
            if line == "/mcp":
                print(context.mcp_config_path or "MCP config not found.")
                continue
            if line == "/models":
                ui.note("Querying models through the language server...")
                send_contextual_prompt(agent, context, models_prompt())
                continue
            if line == "/quota":
                ui.note("Querying quota through the language server...")
                send_contextual_prompt(agent, context, quota_prompt())
                continue
            if line == "/attach":
                agent.terminate()
                return attach(args)
            if line == "/doctor":
                drain_events(agent)
                doctor(args)
                continue

            send_contextual_prompt(agent, context, line)
            # Give quick responses a chance to render before showing the next prompt.
            try:
                event = agent.events.get(timeout=0.25)
                if event is None:
                    return agent.poll() or 0
                print(event, end="" if event.endswith("\n") else "\n")
            except queue.Empty:
                pass
    finally:
        signal.signal(signal.SIGINT, old_sigint)
        try:
            readline.write_history_file(history_file)
        except OSError:
            pass
        agent.terminate()

    return 0


def lsp(args: argparse.Namespace) -> int:
    extra = ["-enable_lsp", "-lsp_port", str(args.port)]
    if args.http_port is not None:
        extra.extend(["-http_server_port", str(args.http_port)])
    if args.https_port is not None:
        extra.extend(["-https_server_port", str(args.https_port)])
    return run_ls(args, extra)


def raw(args: argparse.Namespace) -> int:
    ls_args = list(args.ls_args)
    if ls_args and ls_args[0] == "--":
        ls_args = ls_args[1:]
    paths = resolve_paths()
    return subprocess.call([str(paths.language_server), *ls_args], cwd=workspace_cwd(args))


def doctor(args: argparse.Namespace) -> int:
    ui = UI(not getattr(args, "no_color", False))
    paths = resolve_paths()
    problems: list[str] = []

    ui.header("Doctor", "Validating local installation")
    print(f"Discovery:        {paths.source}")
    print(f"Antigravity home: {paths.home}")
    print(f"Language server:  {paths.language_server}")

    if not paths.home.exists():
        problems.append("Antigravity install root does not exist.")
    if not paths.language_server.exists():
        problems.append("Language server not found.")
    elif not os.access(paths.language_server, os.X_OK):
        problems.append("Language server exists, but is not executable.")

    qemu = shutil.which("qemu-x86_64")
    print(f"qemu-x86_64:      {qemu or 'not found'}")
    if qemu is None:
        problems.append("qemu-x86_64 was not found in PATH; the current wrapper depends on it.")

    print(f"Gemini dir:       {args.gemini_dir}")
    print(f"App data dir:     {args.app_data_dir}")
    print(f"Workspace:        {workspace_cwd(args)}")
    print(f"Kit dir:          {kit_dir(args)}")
    print(f"MCP config:       {resolve_mcp_config(args) or 'not found'}")
    print(f"Skills dirs:      {', '.join(str(path) for path in skills_dirs(args)) or 'none'}")

    if paths.language_server.exists():
        try:
            completed = subprocess.run(
                [str(paths.language_server), "-stamp"],
                cwd=workspace_cwd(args),
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                timeout=10,
                check=False,
            )
            if completed.stdout.strip():
                print("\nStamp:")
                print(completed.stdout.strip())
            if completed.returncode != 0:
                problems.append(f"`-stamp` returned code {completed.returncode}.")
        except Exception as exc:
            problems.append(f"Failed to run `-stamp`: {exc}")

    if problems:
        print("\nProblems:")
        for problem in problems:
            print(f"- {problem}")
        return 1

    print("\nOK")
    return 0


def add_common_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--workspace", default=".", help="Directory used as the language server cwd.")
    parser.add_argument("--gemini-dir", default=os.environ.get("AGY_GEMINI_DIR", ".gemini"))
    parser.add_argument("--app-data-dir", default=os.environ.get("AGY_APP_DATA_DIR", "antigravity"))
    parser.add_argument("--workspace-id", default="")
    parser.add_argument("--conversation", default="")
    parser.add_argument("--conversation-path", default="")
    parser.add_argument("-c", "--continue", dest="continue_chat", action="store_true")
    parser.add_argument("--dangerously-skip-permissions", action="store_true")
    parser.add_argument("--model-api-client-type", choices=["ccpa", "gemini"], default="")
    parser.add_argument("--api-server-url", default="")
    parser.add_argument("--inference-api-server-url", default="")
    parser.add_argument("--ide-name", default="antigravity-cli")
    parser.add_argument("--kit-dir", default=os.environ.get("AGY_KIT_DIR", str(DEFAULT_KIT_DIR)))
    parser.add_argument("--system", default="", help="System prompt injected into messages.")
    parser.add_argument("--system-file", default="", help="File containing a system prompt.")
    parser.add_argument("--skills-dir", action="append", default=[], help="Extra skills directory.")
    parser.add_argument("--skill", action="append", default=[], help="Skill to load into context.")
    parser.add_argument("--mcp-config", default=os.environ.get("AGY_MCP_CONFIG", ""))
    parser.add_argument("--no-color", action="store_true")


def skills_command(args: argparse.Namespace) -> int:
    skills = discover_skills(args)
    if args.skills_action == "list":
        ui = UI(not args.no_color)
        ui.header("Skills", f"{len(skills)} found")
        for name, path in skills.items():
            print(f"{ui.style(name, ui.green, ui.bold)}  {ui.style(str(path), ui.dim)}")
        return 0
    if args.skills_action == "show":
        path = skills.get(args.name)
        if path is None:
            print(f"Skill not found: {args.name}", file=sys.stderr)
            return 1
        print(read_text_file(path))
        return 0
    return 1


def mcp_command(args: argparse.Namespace) -> int:
    ui = UI(not args.no_color)
    source_arg = getattr(args, "source", "")
    target_arg = getattr(args, "target", "")
    source = Path(source_arg).expanduser().resolve() if source_arg else kit_dir(args) / "mcp_config.json"
    target = Path(target_arg).expanduser().resolve() if target_arg else DEFAULT_USER_MCP_CONFIG
    if args.mcp_action == "path":
        print(resolve_mcp_config(args) or target)
        return 0
    if args.mcp_action == "show":
        path = resolve_mcp_config(args) or target
        if not path.exists():
            print(f"MCP config not found: {path}", file=sys.stderr)
            return 1
        print(path.read_text(encoding="utf-8"))
        return 0
    if args.mcp_action == "install":
        if not source.exists():
            print(f"MCP source not found: {source}", file=sys.stderr)
            return 1
        raw_text = source.read_text(encoding="utf-8")
        try:
            parsed = json.loads(strip_json_comments(raw_text))
        except json.JSONDecodeError:
            parsed = {"mcpServers": {}}
            ui.warn("Source config contains invalid placeholders/comments; creating a clean structure.")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(parsed, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        ui.note(f"MCP config installed at {target}")
        return 0
    return 1


def models_command(args: argparse.Namespace) -> int:
    prompt = build_context(args).render_for_prompt(models_prompt())
    return run_ls(args, ["-cli", "-print", prompt])


def quota_command(args: argparse.Namespace) -> int:
    prompt = build_context(args).render_for_prompt(quota_prompt())
    return run_ls(args, ["-cli", "-print", prompt])


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agy-agent",
        description="CLI harness for the Antigravity IDE language-server agent.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    ask_parser = subparsers.add_parser("ask", help="Run a one-shot prompt and print the response.")
    add_common_options(ask_parser)
    ask_parser.add_argument("prompt", nargs="*")
    ask_parser.set_defaults(func=ask)

    repl_parser = subparsers.add_parser("repl", help="Open the language server agent_mode REPL.")
    add_common_options(repl_parser)
    repl_parser.set_defaults(func=repl)

    chat_parser = subparsers.add_parser("chat", help="Interactive local prompt UI backed by agent_mode.")
    add_common_options(chat_parser)
    chat_parser.set_defaults(func=chat)

    attach_parser = subparsers.add_parser("attach", help="Attach the terminal directly to native agent_mode.")
    add_common_options(attach_parser)
    attach_parser.set_defaults(func=attach)

    lsp_parser = subparsers.add_parser("lsp", help="Start the language server with LSP enabled.")
    add_common_options(lsp_parser)
    lsp_parser.add_argument("--port", type=int, default=0, help="LSP port. 0 lets the server choose.")
    lsp_parser.add_argument("--http-port", type=int)
    lsp_parser.add_argument("--https-port", type=int)
    lsp_parser.set_defaults(func=lsp)

    raw_parser = subparsers.add_parser("raw", help="Pass flags directly to the language server.")
    raw_parser.add_argument("--workspace", default=".", help="Directory used as the language server cwd.")
    raw_parser.add_argument("ls_args", nargs=argparse.REMAINDER)
    raw_parser.set_defaults(func=raw)

    models_parser = subparsers.add_parser("models", help="Ask Antigravity for available models.")
    add_common_options(models_parser)
    models_parser.set_defaults(func=models_command)

    quota_parser = subparsers.add_parser("quota", help="Ask Antigravity for usage and quota state.")
    add_common_options(quota_parser)
    quota_parser.set_defaults(func=quota_command)

    doctor_parser = subparsers.add_parser("doctor", help="Validate the local Antigravity installation.")
    add_common_options(doctor_parser)
    doctor_parser.set_defaults(func=doctor)

    skills_parser = subparsers.add_parser("skills", help="List or show available skills.")
    add_common_options(skills_parser)
    skills_subparsers = skills_parser.add_subparsers(dest="skills_action", required=True)
    skills_list = skills_subparsers.add_parser("list", help="List skills.")
    add_common_options(skills_list)
    skills_list.set_defaults(func=skills_command)
    skills_show = skills_subparsers.add_parser("show", help="Show a skill.")
    add_common_options(skills_show)
    skills_show.add_argument("name")
    skills_show.set_defaults(func=skills_command)

    mcp_parser = subparsers.add_parser("mcp", help="Manage Antigravity MCP config.")
    add_common_options(mcp_parser)
    mcp_subparsers = mcp_parser.add_subparsers(dest="mcp_action", required=True)
    mcp_path = mcp_subparsers.add_parser("path", help="Show MCP config path.")
    add_common_options(mcp_path)
    mcp_path.set_defaults(func=mcp_command)
    mcp_show = mcp_subparsers.add_parser("show", help="Show MCP config.")
    add_common_options(mcp_show)
    mcp_show.set_defaults(func=mcp_command)
    mcp_install = mcp_subparsers.add_parser("install", help="Install MCP config into ~/.gemini/antigravity.")
    add_common_options(mcp_install)
    mcp_install.add_argument("--source", default="")
    mcp_install.add_argument("--target", default="")
    mcp_install.set_defaults(func=mcp_command)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    if argv is None and len(sys.argv) == 1:
        argv = ["chat"]
    elif argv is not None and len(argv) == 0:
        argv = ["chat"]
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except FileNotFoundError as exc:
        print(f"Erro: {exc}", file=sys.stderr)
        return 127


if __name__ == "__main__":
    raise SystemExit(main())
