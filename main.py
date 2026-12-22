# ╔══════════════════════════════════════════════════════════════════╗
# ║           PARMANA — Entry Point                                 ║
# ║  CLI interface + channel launcher.                              ║
# ║  Run: python main.py [--provider X] [--model Y] [--channel Z]  ║
# ╚══════════════════════════════════════════════════════════════════╝

from __future__ import annotations

import asyncio
import logging
import os
import sys
import warnings
from pathlib import Path
from typing import Optional

# ── Load .env before anything else ───────────────────────────────────────────
from dotenv import load_dotenv
load_dotenv(override=True)

# ── Quiet noisy third-party loggers/progress bars by default ─────────────────
os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
os.environ.setdefault("HF_HUB_VERBOSITY", "error")

_log_level = os.getenv("LOG_LEVEL", "ERROR").upper()
if _log_level != "DEBUG":
    warnings.filterwarnings("ignore")
logging.basicConfig(
    level=_log_level,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
if _log_level != "DEBUG":
    for _noisy in (
        "httpx",
        "httpx2",
        "httpcore",
        "huggingface_hub",
        "sentence_transformers",
        "transformers",
        "chromadb",
        "qianfan",
        "bce_python_sdk",
    ):
        logging.getLogger(_noisy).setLevel(logging.ERROR)
logger = logging.getLogger(__name__)

import typer
from rich.console import Console
from rich.markdown import Markdown
from rich.prompt import Prompt
from rich.rule import Rule
from rich.text import Text
from rich.theme import Theme

# ── Skill auto-registration (import triggers registry.register()) ─────────────
import Skills.web_search   # noqa: F401
import Skills.calculator   # noqa: F401
import Skills.code_runner  # noqa: F401
import Skills.mac_actions    # noqa: F401
import Skills.md_skills      # noqa: F401
import Skills.browser_skill  # noqa: F401
import Skills.mail_whatsapp  # noqa: F401
import Skills.wa_bridge_skill # noqa: F401

from core.agent import Agent
from core.cli_menu import select_option
from core.setup_wizard import has_configured_provider, run_setup_wizard
from Skills.registry import registry

# ── Rich Console ──────────────────────────────────────────────────────────────
_THEME = Theme({
    "provider": "dim cyan",
    "model":    "dim cyan",
    "tool":     "yellow",
    "error":    "bold red",
    "meta":     "dim white",
    "prompt":   "bold green",
    "banner":   "bold white",
})

console = Console(theme=_THEME, highlight=False)

# ── Typer App ─────────────────────────────────────────────────────────────────
app = typer.Typer(
    name="nic",
    help="NIC 2.0 — multi-provider AI assistant for Windows & macOS.",
    add_completion=False,
    pretty_exceptions_show_locals=False,
)


# ── CLI REPL ──────────────────────────────────────────────────────────────────

async def _repl(
    agent: Agent,
    stream: bool,
    show_provider: bool,
    show_tokens: bool,
    prompt_symbol: str,
    show_menu: bool = True,
):
    """Interactive REPL loop."""
    console.print(
        f"[banner]Pramāṇa[/banner] [meta]·[/meta] "
        f"[provider]{agent._default_provider}[/provider] [meta]·[/meta] "
        f"[tool]{', '.join(agent.skills) or 'none'}[/tool]\n"
        "[meta]Type /menu for arrow-key options, /help for commands, /exit to quit.[/meta]"
    )

    if show_menu and sys.stdin.isatty() and sys.stdout.isatty():
        should_continue = await _run_interactive_menu(agent)
        if not should_continue:
            console.print("[meta]bye.[/meta]")
            return

    while True:
        # ── Input ──────────────────────────────────────────────────────────
        try:
            raw = Prompt.ask(f"\n[prompt]{prompt_symbol}[/prompt]")
        except (KeyboardInterrupt, EOFError):
            console.print("\n[meta]bye.[/meta]")
            break

        user_input = raw.strip()
        if not user_input:
            continue

        # ── Built-in REPL commands ─────────────────────────────────────────
        if user_input.lower() in ("/exit", "/quit", "exit", "quit"):
            console.print("[meta]bye.[/meta]")
            break

        if user_input.lower() in ("/menu", "/m"):
            if not await _run_interactive_menu(agent):
                console.print("[meta]bye.[/meta]")
                break
            continue

        if user_input.lower() == "/setup":
            chosen = run_setup_wizard(console=console)
            if chosen:
                agent.reload_router(provider=chosen)
            continue

        if user_input.lower() == "/help":
            _print_help()
            continue

        if user_input.lower() == "/status":
            _print_status(agent)
            continue

        if user_input.lower() == "/new":
            agent.clear_session()
            console.print("[meta]Session cleared.[/meta]")
            continue

        if user_input.lower() == "/reset":
            agent.reset()
            console.print("[meta]Full reset: session + vector memory cleared.[/meta]")
            continue

        if user_input.lower() == "/providers":
            console.print("[meta]Loaded:[/meta] " + ", ".join(agent.providers))
            continue

        if user_input.lower() == "/skills":
            console.print("[meta]Skills:[/meta] " + ", ".join(agent.skills))
            continue

        if user_input.lower() == "/provider":
            _pick_provider(agent)
            continue

        if user_input.lower().startswith("/provider "):
            _cmd_set_provider(agent, user_input)
            continue

        if user_input.lower().startswith("/model "):
            _cmd_set_model(agent, user_input)
            continue

        if user_input.lower() == "/task":
            _pick_task(agent)
            continue

        if user_input.lower().startswith("/task "):
            _cmd_set_task(agent, user_input)
            continue

        if user_input.lower().startswith("/image "):
            await _cmd_image(agent, user_input, show_provider)
            continue

        if user_input.lower() == "/memory":
            mem_txt = agent._user_memory.read_memory()
            console.print(Markdown(mem_txt or "_MEMORY.md is empty. Chat a bit and run `/consolidate`._"))
            continue

        if user_input.lower() == "/consolidate":
            res = await agent.consolidate_memory()
            console.print(f"[prompt]✓ Memory consolidated[/prompt] [meta]{res.get('history_entry', '')}[/meta]")
            continue

        if user_input.lower().startswith("/reload"):
            agent._prompt.reload_template()
            console.print("[meta]system_prompt.txt reloaded.[/meta]")
            continue

        verify_turn = False
        if user_input.lower().startswith("/verify "):
            verify_turn = True
            user_input = user_input[8:].strip()
            if not user_input:
                console.print("[meta]Usage: /verify <question>[/meta]")
                continue

        # ── Agent turn ────────────────────────────────────────────────────
        console.print()

        collected_tokens: list[str] = []

        def on_token(delta: str) -> None:
            console.print(delta, end="", markup=False)
            collected_tokens.append(delta)

        try:
            result = await agent.run(
                user_input=user_input,
                stream=stream and not verify_turn,
                on_token=on_token if (stream and not verify_turn) else None,
                verify=verify_turn,
            )
        except Exception as e:
            console.print(f"\n[error]Error: {e}[/error]")
            if _log_level == "DEBUG":
                logger.exception(e)
            continue

        # If non-streamed (or after tool-calling/verify rounds), print final reply
        if not stream or verify_turn or result.tool_calls:
            if stream and result.tool_calls and not verify_turn:
                console.print()
            try:
                console.print(Markdown(result.reply))
            except Exception:
                console.print(result.reply)
        else:
            console.print()

        if getattr(result, "verified", False) and getattr(result, "proofs", None):
            ok_cnt = sum(1 for p in result.proofs if p.get("verified"))
            score_txt = (
                f" · {int(result.agreement_score * 100)}% consensus"
                if result.agreement_score is not None
                else ""
            )
            console.print(f"[prompt]✓ Verified ({ok_cnt}/{len(result.proofs)} proofs{score_txt})[/prompt]")

        # Tool call summary
        if result.tool_calls:
            console.print()
            for tc in result.tool_calls:
                console.print(
                    f"[tool]⚙ {tc['tool']}[/tool]",
                    end="  ",
                )
            console.print()

        # Footer
        if show_provider or show_tokens:
            parts = []
            if show_provider:
                parts.append(
                    f"[provider]{result.provider}[/provider]"
                    f"[meta]/[/meta][model]{result.model}[/model]"
                )
            if show_tokens:
                parts.append(
                    f"[meta]in={result.input_tokens} "
                    f"out={result.output_tokens} "
                    f"({result.latency_ms:.0f}ms)[/meta]"
                )
            console.print(Rule(" ".join(parts), style="dim white"))


# ── REPL Helper Commands ──────────────────────────────────────────────────────

def _print_help() -> None:
    console.print(
        "[bold]/menu[/bold]            interactive arrow-key menu\n"
        "[bold]/setup[/bold]           configure provider + API key (.env)\n"
        "[bold]/help[/bold]            this message\n"
        "[bold]/status[/bold]          agent + memory status\n"
        "[bold]/new[/bold]             clear session memory\n"
        "[bold]/reset[/bold]           clear session + vector memory\n"
        "[bold]/providers[/bold]       list loaded providers\n"
        "[bold]/skills[/bold]          list enabled skills\n"
        "[bold]/provider \\[name][/bold] switch provider (arrow menu if omitted)\n"
        "[bold]/model <name>[/bold]    switch model\n"
        "[bold]/task \\[type][/bold]     hint routing (arrow menu if omitted)\n"
        "[bold]/image <path>[/bold]    analyze an image file\n"
        "[bold]/reload[/bold]          hot-reload system_prompt.txt\n"
        "[bold]/exit[/bold]            quit"
    )


def _pick_provider(agent: Agent) -> None:
    options = [
        (p, f"{p} (active)" if p == agent._default_provider else p)
        for p in agent.providers
    ]
    choice = select_option("Select Provider", options)
    if choice:
        agent.set_provider(choice)
        console.print(f"[meta]provider →[/meta] [provider]{choice}[/provider]")


def _pick_task(agent: Agent) -> None:
    routing = agent._cfg.get("routing", {})
    options = [(t, f"{t} → {prov}") for t, prov in routing.items()]
    choice = select_option("Route by Task", options)
    if choice:
        provider = routing[choice]
        try:
            agent.set_provider(provider)
            console.print(f"[meta]task={choice} → provider=[/meta][provider]{provider}[/provider]")
        except Exception as e:
            console.print(f"[error]{e}[/error]")


async def _run_interactive_menu(agent: Agent) -> bool:
    """Arrow-key action menu. Returns True to enter/stay in chat REPL, False to exit."""
    while True:
        choice = select_option(
            "Pramāṇa",
            [
                ("chat", f"Start Chat ({agent._default_provider})"),
                ("setup", "Setup Provider & API Key"),
                ("provider", f"Switch Provider ({len(agent.providers)} loaded)"),
                ("task", "Route by Task (code / fast / reasoning / local)"),
                ("demo", "Run AI Harness Demo"),
                ("bench", "Benchmark Providers (sim)"),
                ("status", "Show Status & Skills"),
                ("exit", "Exit"),
            ],
        )
        if choice is None or choice == "chat":
            return True
        if choice == "exit":
            return False
        if choice == "setup":
            chosen = run_setup_wizard(console=console)
            if chosen:
                agent.reload_router(provider=chosen)
            continue
        if choice == "provider":
            _pick_provider(agent)
            continue
        if choice == "task":
            _pick_task(agent)
            continue
        if choice == "status":
            _print_status(agent)
            continue
        if choice == "demo":
            await _run_demo_showcase(agent, live=False)
            continue
        if choice == "bench":
            await _run_bench_suite(
                agent,
                prompt="Explain the difference between threads and asyncio in two sentences.",
                providers=None,
                sim=True,
            )
            continue


def _print_status(agent: Agent) -> None:
    s = agent.status()
    lines = [
        f"[meta]provider:[/meta]  [provider]{s['provider']}[/provider]",
        f"[meta]loaded:[/meta]    [meta]{', '.join(s['providers_loaded'])}[/meta]",
        f"[meta]skills:[/meta]    [tool]{', '.join(s['skills'])}[/tool]",
        f"[meta]session:[/meta]   [meta]{s['session']}[/meta]",
        f"[meta]vector:[/meta]    [meta]{s['vector']}[/meta]",
    ]
    console.print("\n".join(lines))


def _cmd_set_provider(agent: Agent, raw: str) -> None:
    parts = raw.split(maxsplit=1)
    if len(parts) < 2:
        console.print("[error]Usage: /provider <name>[/error]")
        return
    name = parts[1].strip()
    try:
        agent.set_provider(name)
        console.print(f"[meta]provider →[/meta] [provider]{name}[/provider]")
    except Exception as e:
        console.print(f"[error]{e}[/error]")


def _cmd_set_model(agent: Agent, raw: str) -> None:
    parts = raw.split(maxsplit=1)
    if len(parts) < 2:
        console.print("[error]Usage: /model <name>[/error]")
        return
    model = parts[1].strip()
    provider = agent._default_provider
    try:
        agent.set_provider(provider, model=model)
        console.print(f"[meta]model →[/meta] [model]{model}[/model]")
    except Exception as e:
        console.print(f"[error]{e}[/error]")


def _cmd_set_task(agent: Agent, raw: str) -> None:
    parts = raw.split(maxsplit=1)
    if len(parts) < 2:
        console.print("[error]Usage: /task <type>[/error]")
        return
    task = parts[1].strip()
    routing = agent._cfg.get("routing", {})
    if task not in routing:
        console.print(
            f"[error]Unknown task '{task}'. Valid: {', '.join(routing.keys())}[/error]"
        )
        return
    provider = routing[task]
    try:
        agent.set_provider(provider)
        console.print(f"[meta]task={task} → provider=[/meta][provider]{provider}[/provider]")
    except Exception as e:
        console.print(f"[error]{e}[/error]")


async def _cmd_image(agent: Agent, raw: str, show_provider: bool) -> None:
    parts = raw.split(maxsplit=1)
    if len(parts) < 2:
        console.print("[error]Usage: /image <path_or_url>[/error]")
        return
    source = parts[1].strip()
    prompt = Prompt.ask("[meta]Prompt (or Enter for default)[/meta]") or "Describe this image."

    console.print()
    try:
        result = await agent.run(user_input=prompt, image=source)
        try:
            console.print(Markdown(result.reply))
        except Exception:
            console.print(result.reply)
        if show_provider:
            console.print(Rule(
                f"[provider]{result.provider}[/provider][meta]/[/meta][model]{result.model}[/model]",
                style="dim white",
            ))
    except Exception as e:
        console.print(f"[error]Vision error: {e}[/error]")


# ── Typer Commands ────────────────────────────────────────────────────────────

def _start_cli(
    provider: Optional[str],
    model: Optional[str],
    stream: bool,
    show_provider: bool,
    show_tokens: bool,
    prompt_symbol: str,
    config: str,
) -> None:
    if sys.stdin.isatty() and sys.stdout.isatty() and not provider and not has_configured_provider():
        chosen = run_setup_wizard(console=console)
        if chosen:
            provider = chosen

    agent = Agent(config_path=config)

    if provider:
        agent.set_provider(provider, model=model)
    elif model:
        agent.set_provider(agent._default_provider, model=model)

    asyncio.run(_repl(
        agent=agent,
        stream=stream,
        show_provider=show_provider,
        show_tokens=show_tokens,
        prompt_symbol=prompt_symbol,
    ))


@app.command()
def setup(
    env_file: str = typer.Option(".env", "--env", help="Path to .env file."),
):
    """Run the interactive Provider + API Key setup wizard."""
    run_setup_wizard(env_path=env_file, console=console)


@app.command()
def bridge(
    config: str = typer.Option("config.yaml", "--config", "-c"),
    env_file: str = typer.Option(".env", "--env", help="Path to .env file."),
):
    """Run JSON-lines stdin/stdout bridge for the macOS SwiftUI app."""
    from core.mac_bridge import run_bridge_loop

    asyncio.run(run_bridge_loop(config_path=config, env_path=env_file))


@app.command()
def web(
    host: str = typer.Option("127.0.0.1", "--host"),
    port: int = typer.Option(8787, "--port"),
    open_browser: bool = typer.Option(True, "--open/--no-open"),
    config: str = typer.Option("config.yaml", "--config", "-c"),
    env_file: str = typer.Option(".env", "--env"),
):
    """Launch the cross-platform NIC 2.0 Web Console (Windows/Mac/Linux)."""
    from web_ui import run_web_server

    run_web_server(host=host, port=port, open_browser=open_browser, config_path=config, env_path=env_file)


@app.callback(invoke_without_command=True)
def default_main(
    ctx: typer.Context,
    provider: Optional[str] = typer.Option(None, "--provider", "-p", help="LLM provider to use."),
    model:    Optional[str] = typer.Option(None, "--model",    "-m", help="Model name."),
    stream:   bool          = typer.Option(True,  "--stream/--no-stream", help="Stream tokens."),
    show_provider: bool     = typer.Option(True,  "--show-provider/--hide-provider"),
    show_tokens:   bool     = typer.Option(False, "--show-tokens/--hide-tokens"),
    prompt_symbol: str      = typer.Option("▸",   "--symbol", help="CLI prompt symbol."),
    config:   str           = typer.Option("config.yaml", "--config", "-c"),
):
    """NIC 2.0 — multi-provider AI assistant (defaults to interactive CLI)."""
    if ctx.invoked_subcommand is None:
        _start_cli(
            provider=provider,
            model=model,
            stream=stream,
            show_provider=show_provider,
            show_tokens=show_tokens,
            prompt_symbol=prompt_symbol,
            config=config,
        )


@app.command()
def cli(
    provider: Optional[str] = typer.Option(None, "--provider", "-p", help="LLM provider to use."),
    model:    Optional[str] = typer.Option(None, "--model",    "-m", help="Model name."),
    stream:   bool          = typer.Option(True,  "--stream/--no-stream", help="Stream tokens."),
    show_provider: bool     = typer.Option(True,  "--show-provider/--hide-provider"),
    show_tokens:   bool     = typer.Option(False, "--show-tokens/--hide-tokens"),
    prompt_symbol: str      = typer.Option("▸",   "--symbol", help="CLI prompt symbol."),
    config:   str           = typer.Option("config.yaml", "--config", "-c"),
):
    """Start Pramāṇa in interactive CLI mode."""
    _start_cli(
        provider=provider,
        model=model,
        stream=stream,
        show_provider=show_provider,
        show_tokens=show_tokens,
        prompt_symbol=prompt_symbol,
        config=config,
    )


@app.command()
def telegram(
    config: str = typer.Option("config.yaml", "--config", "-c"),
    webhook_url: Optional[str] = typer.Option(None, "--webhook", help="Use webhook instead of polling."),
    port: int = typer.Option(8443, "--port"),
):
    """Launch the Telegram bot."""
    from Channels.telegram import TelegramChannel
    agent   = Agent(config_path=config)
    bot     = TelegramChannel(agent)
    if webhook_url:
        asyncio.run(bot.run_webhook(webhook_url=webhook_url, port=port))
    else:
        bot.run_polling()


@app.command()
def whatsapp(
    config: str = typer.Option("config.yaml", "--config", "-c"),
    host:   str = typer.Option("0.0.0.0", "--host"),
    port:   int = typer.Option(8080, "--port"),
):
    """Launch the WhatsApp webhook server."""
    from Channels.whatsapp import WhatsAppChannel
    agent   = Agent(config_path=config)
    channel = WhatsAppChannel(agent)
    channel.run(host=host, port=port)


@app.command()
def status(
    config: str = typer.Option("config.yaml", "--config", "-c"),
):
    """Print agent status and exit."""
    agent = Agent(config_path=config)
    _print_status(agent)


@app.command()
def run(
    message: str            = typer.Argument(..., help="Single message to send."),
    provider: Optional[str] = typer.Option(None, "--provider", "-p"),
    model:    Optional[str] = typer.Option(None, "--model",    "-m"),
    config:   str           = typer.Option("config.yaml", "--config", "-c"),
):
    """
    Send a single message non-interactively and print the reply.
    Useful for shell scripting:  python main.py run "what is 2+2"
    """
    agent = Agent(config_path=config)
    if provider:
        agent.set_provider(provider, model=model)

    async def _once() -> None:
        result = await agent.run(user_input=message, stream=False)
        try:
            console.print(Markdown(result.reply))
        except Exception:
            console.print(result.reply)

    asyncio.run(_once())


async def _run_demo_showcase(agent: Agent, live: bool = False) -> None:
    """Execute the AI Harness demo showcase."""
    from rich.table import Table
    from core.agent import _parse_tool_calls
    from LLM_Gateway.provider_router import BaseAdapter, Message, ProviderResponse, ProviderRouter

    console.print(
        f"[banner]Pramāṇa — AI Harness Demo[/banner]\n"
        f"[meta]Loaded providers:[/meta] [provider]{len(agent.providers)}[/provider]  "
        f"[meta]Active skills:[/meta] [tool]{', '.join(agent.skills)}[/tool]\n"
    )

    routing_table = Table(title="1. Intent-Based Task Routing", show_header=True)
    routing_table.add_column("Task Hint", style="cyan")
    routing_table.add_column("Target Provider", style="green")
    for task_name, prov in agent._cfg.get("routing", {}).items():
        routing_table.add_row(task_name, str(prov))
    console.print(routing_table)

    class _SimAdapter(BaseAdapter):
        def __init__(self, name: str, fail: bool = False):
            super().__init__(name, {"default_model": f"{name}-demo"})
            self._fail = fail

        async def chat(self, messages, model=None, stream=False, **kwargs):
            if self._fail:
                raise RuntimeError(f"{self.name} rate-limit / timeout")
            return ProviderResponse(
                text="Recovered seamlessly via fallback chain.",
                provider=self.name,
                model=self._model(model),
                input_tokens=18,
                output_tokens=12,
                latency_ms=42.0,
            )

    sim_router = ProviderRouter.__new__(ProviderRouter)
    sim_router._cfg = {}
    sim_router._routing = {"fast": "groq"}
    sim_router._fallback_chain = ["openai", "anthropic", "groq"]
    sim_router._default = "openai"
    sim_router._providers = {
        "openai": _SimAdapter("openai", fail=True),
        "anthropic": _SimAdapter("anthropic", fail=False),
        "groq": _SimAdapter("groq", fail=False),
    }

    fb_resp = await sim_router.chat([Message(role="user", content="ping")], provider="openai")
    console.print(
        f"\n[bold]2. Fallback Resilience:[/bold] primary=[error]openai (failed)[/error] "
        f"→ recovered via [provider]{fb_resp.provider}[/provider] ({fb_resp.latency_ms:.1f}ms)"
    )

    raw_output = '<tool name="calculator"><args>{"expression": "x**2 - 5*x + 6", "mode": "solve"}</args></tool>'
    parsed = _parse_tool_calls(raw_output)
    calc_res = await registry.call(parsed[0]["tool"], parsed[0]["args"])
    conv_res = await registry.call("unit_convert", {"value": 42, "from_unit": "km", "to_unit": "m"})
    console.print(
        f"[bold]3. Normalized Tool Call:[/bold] parsed={parsed[0]} → [tool]{calc_res.output}[/tool]"
    )
    console.print(f"[bold]   Unit Conversion:[/bold] 42 km → [tool]{conv_res.output}[/tool]")

    if live:
        console.print("\n[bold]4. Live Provider Turn:[/bold]")
        res = await agent.run(user_input="In one sentence, explain what an AI harness does.", stream=False)
        console.print(res.reply)
        console.print(
            f"[meta]provider={res.provider} model={res.model} "
            f"latency={res.latency_ms:.0f}ms tokens={res.input_tokens}+{res.output_tokens}[/meta]"
        )


@app.command()
def demo(
    config: str = typer.Option("config.yaml", "--config", "-c"),
    live: bool = typer.Option(False, "--live", help="Also run a live turn against the configured provider."),
):
    """Run an offline-ready AI Harness showcase (routing, fallback, tools, memory)."""
    agent = Agent(config_path=config)
    asyncio.run(_run_demo_showcase(agent, live=live))


async def _run_bench_suite(
    agent: Agent,
    prompt: str,
    providers: Optional[str],
    sim: bool,
) -> None:
    from rich.markup import escape
    from rich.table import Table
    from LLM_Gateway.provider_router import BaseAdapter, Message, ProviderResponse

    target_names = (
        [p.strip() for p in providers.split(",") if p.strip()]
        if providers
        else [p for p in ("openai", "anthropic", "groq", "gemini") if p in agent.providers]
    )

    if not target_names:
        console.print("[error]No matching providers loaded.[/error]")
        raise typer.Exit(code=1)

    if sim:
        class _BenchSim(BaseAdapter):
            def __init__(self, name: str, idx: int):
                super().__init__(name, {"default_model": f"{name}-sim"})
                self._idx = idx

            async def chat(self, messages, model=None, stream=False, **kwargs):
                await asyncio.sleep(0.02 * (self._idx + 1))
                return ProviderResponse(
                    text=f"[{self.name}] Threads share memory via OS scheduling; asyncio uses cooperative single-thread event loops.",
                    provider=self.name,
                    model=self._model(model),
                    input_tokens=16,
                    output_tokens=22,
                    latency_ms=20.0 * (self._idx + 1),
                )

        adapters = {n: _BenchSim(n, i) for i, n in enumerate(target_names)}
    else:
        adapters = {n: agent._router.get(n) for n in target_names}

    async def _probe(name: str):
        try:
            resp = await adapters[name].chat([Message(role="user", content=prompt)], stream=False)
            preview = escape((resp.text or "").replace("\n", " ")[:48])
            return name, resp.model, f"{resp.latency_ms:.1f}", f"{resp.input_tokens}/{resp.output_tokens}", "OK", preview
        except Exception as e:
            return name, "-", "-", "-", "ERR", escape(str(e)[:48])

    results = await asyncio.gather(*(_probe(n) for n in target_names))
    table = Table(title=f"Pramāṇa — Provider Benchmark ({'sim' if sim else 'live'})")
    table.add_column("Provider", style="cyan")
    table.add_column("Model", style="white")
    table.add_column("Latency (ms)", justify="right", style="green")
    table.add_column("Tokens (In/Out)", justify="right")
    table.add_column("Status")
    table.add_column("Preview", style="dim white")
    for row in results:
        table.add_row(*row)
    console.print(table)


@app.command()
def bench(
    prompt: str = typer.Option(
        "Explain the difference between threads and asyncio in two sentences.",
        "--prompt",
        help="Prompt to benchmark across providers.",
    ),
    providers: Optional[str] = typer.Option(
        None,
        "--providers",
        "-p",
        help="Comma-separated provider names (defaults to openai,anthropic,groq,gemini).",
    ),
    sim: bool = typer.Option(
        False,
        "--sim",
        help="Run offline benchmark simulation without external API calls.",
    ),
    config: str = typer.Option("config.yaml", "--config", "-c"),
):
    """Benchmark latency, token usage, and status across multiple LLM providers."""
    agent = Agent(config_path=config)
    asyncio.run(_run_bench_suite(agent, prompt=prompt, providers=providers, sim=sim))


@app.command()
def verify(
    message: str = typer.Argument(..., help="Prompt to cross-check across models & tools."),
    config: str = typer.Option("config.yaml", "--config", "-c"),
):
    """Run multi-model Pramāṇa verification with proof receipts."""
    agent = Agent(config_path=config)

    async def _run() -> None:
        res = await agent.run(user_input=message, stream=False, verify=True)
        console.print(Markdown(res.reply))
        ok_cnt = sum(1 for p in res.proofs if p.get("verified"))
        console.print(f"[prompt]✓ Verified · {res.provider} · {ok_cnt}/{len(res.proofs)} proofs[/prompt]")

    asyncio.run(_run())


skill_app = typer.Typer(help="Manage Markdown SKILL.md packs.")
app.add_typer(skill_app, name="skill")


@skill_app.command("add")
def skill_add(source: str = typer.Argument(..., help="Local SKILL.md path or GitHub/raw URL.")):
    """Install a SKILL.md pack into ~/.parmana/skills/."""
    from Skills.md_skills import install_md_skill

    spec = install_md_skill(source)
    console.print(f"[prompt]✓ Installed skill '{spec.name}' → {spec.path}[/prompt]")


@skill_app.command("list")
def skill_list():
    """List loaded Markdown SKILL.md packs."""
    from Skills.md_skills import discover_md_skills

    for s in discover_md_skills():
        console.print(f"[tool]{s.name}[/tool] — {s.description} [meta]({s.path})[/meta]")


# ── Entry ─────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    app()
