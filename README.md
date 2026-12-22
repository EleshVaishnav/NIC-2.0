# NIC 2.0 — Cross-Platform AI Harness (Windows & macOS)

**NIC 2.0** is an API-first multi-provider AI agent workspace built for **both Windows and macOS**, featuring the clean dark-neon 3-pane desktop UI (`#0b0b0f` / `#111118` / `#00ff88`), tool execution sandbox, consensus verification, memory persistence, Telegram & WhatsApp channels, and Mail automation — with zero local Ollama dependency required.

## Highlights

- **Windows & macOS Desktop-Grade UI**:
  - **Cross-Platform Web Console (`python main.py web`)**: 3-pane desktop UI (Left Sidebar with provider/task routing & chat threads, Center Markdown/Code Chat with Verify proofs, Collapsible Right Harness Inspector with SymPy & Python sandbox + Gateway Bench, Command Palette `Ctrl+K`, Setup Modal, and 7-Tab Settings including Mail & WhatsApp QR).
  - **Native macOS SwiftUI App (`NICMac/`)**: Native Apple Silicon/Intel SwiftUI workspace with global `⌥Space` Spotlight HUD, MenuBarExtra, and live JSON-lines bridge (`main.py bridge`).
- **Multi-Provider LLM Gateway**: Gemini, OpenAI, Groq, and OpenAI-compatible cloud APIs with task-based routing and automatic fallback chains.
- **Sandboxed Tools & Autonomous Routines**: Isolated Python runner, SymPy calculator, web search, readable browser parser, Gmail/Yahoo mail client, WhatsApp Linked-Device Bridge with strict 1-to-1 anti-spam protection, `SKILL.md` packs, and scheduled routines (`routines/*.md`).

## Quick Start

### Windows
1. Install **Python 3.10–3.13** (check *"Add Python to PATH"*) and **Node.js LTS** (optional, for WhatsApp QR).
2. Double-click **`install.bat`**.
3. Double-click **`start_windows.bat`** — **NIC 2.0** opens in an app window at `http://127.0.0.1:8787`.

### macOS
1. Install **Python 3.11+**, **Xcode Command Line Tools** (optional, for `NICMac`), and **Node.js LTS** (optional, for WhatsApp QR).
2. Run:
   ```bash
   chmod +x install_mac.sh start_mac.command
   ./install_mac.sh
   ./start_mac.command
   ```
   Or launch the cross-platform Web Console anytime with `python main.py web`.

## Tests & Verification

```bash
pytest -v
python main.py --help
python main.py status
python main.py demo
python main.py bench --sim
```
