# Credence: Epistemic Trust Engine & Verification Mesh

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](https://opensource.org/licenses/MIT)
[![Python 3.12+](https://img.shields.io/badge/python-3.12+-blue.svg)](https://www.python.org/downloads/release/python-3120/)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)
[![Checked with mypy](https://www.mypy-lang.org/static/mypy_badge.svg)](https://mypy-lang.org/)
[![FastMCP 2.0](https://img.shields.io/badge/FastMCP-2.0-cyan.svg)](https://docs.credence.run/protocols/fastmcp)

**Credence** is an open-source **epistemic** (truth-verification) trust engine, **MCP** (Model Context Protocol — an open plugin protocol that lets AI assistants like Claude and Cursor call external tools) server built on the FastMCP 2.0 Python framework (works with any standard MCP client), and decentralized verification network. It audits web articles, news stories, and research claims for **clickbait, logical fallacies, and deceptive tactics** — backing every finding with **100% exact verbatim quotes from the original text** so there are zero fabricated citations.

Every evaluation produces a cryptographically signed receipt — also called an **attestation** — signed with an **Ed25519** digital signature keypair (your private key signs; your public key, or `pubkey`, lets anyone verify) so anyone can verify it hasn't been tampered with, query it from AI assistants (Claude, Cursor, Google Antigravity IDE, Cline), or share it across a peer network at zero cost.

> **Credence Public Domains:** [`credence.run`](https://credence.run) (main hub & coordinator API) • `https://mcp.credence.run/mcp` (hosted MCP server endpoint — paste into your IDE config, not a browser) • [`credence.nexus`](https://credence.nexus) (mesh map, leaderboard & admin-only hosted Admin Deck) • [`credence.report`](https://credence.report/viewer.html) (browser receipt viewer) • [`docs.credence.run`](https://docs.credence.run) (documentation portal)

---

## ⚡ The Credence Graduation Path

Start at the layer that matches your needs (standalone CLI, Terminal UI [TUI], and Web Viewer interfaces work independently or alongside any tier below). When connected to the shared network, three roles work together (or you can run standalone on your laptop with no server):
* **Consumers (AI Assistants / CLI):** Request credibility checks on URLs or pasted text.
* **Coordinator Nodes (Hosted or Self-Hosted):** Serve cached results, place uncached URLs onto a shared volunteer job queue (**mempool**), and combine signed results into a consensus score.
* **Volunteer Workers:** Claim queued jobs, run a cloud or local Ollama LLM, and submit cryptographically signed receipts.
* **Optional P2P Mesh:** Multiple self-hosted Coordinator Nodes can optionally link into a peer-to-peer (P2P) **mesh**, sharing verified signed receipts directly with neighboring nodes without a central server.

**Prerequisites (Local Tier 1 `stdio` [editor child-process], Tier 2 & CLI — skip if using Hosted Remote MCP):** Credence installs directly from GitHub (not PyPI) and requires `git`, Python 3.12+, and [`uv`](https://docs.astral.sh/uv/) (which provides `uvx` to run Python CLIs in a temporary isolated environment):
* **macOS / Linux:** `curl -LsSf https://astral.sh/uv/install.sh | sh`
* **Windows PowerShell:** `irm https://astral.sh/uv/install.ps1 | iex`
* **After installing `uv`:** Restart your terminal so `uvx` is on your `PATH`. In `uvx --from git+.../credence credence <subcommand>`, `--from` names the GitHub repo and the second `credence` is the CLI command to invoke (not a typo).
* **Optional permanent install:** Run `uv tool install git+https://github.com/artibyrd/credence` to put `credence` on your `PATH`, then replace `uvx --from git+https://github.com/artibyrd/credence credence` with `credence`.

| Tier | Role | Setup Time | Launch Command / Endpoint | Guide |
| :--- | :--- | :--- | :--- | :--- |
| **1. Consume** | MCP Client *(your IDE connects to Credence's FastMCP 2.0 server)* | **< 60s** | Remote `https://mcp.credence.run/mcp` (or IDE `stdio` config — paste into IDE, don't run in terminal: `uvx --from git+https://github.com/artibyrd/credence credence serve --mcp`) | [MCP Quickstart](https://docs.credence.run/quickstart-mcp) |
| **2. Contribute** | Volunteer Worker Daemon *(long-running terminal process)* | **< 2m** | `uvx --from git+https://github.com/artibyrd/credence credence worker --node https://credence.run --model google/gemini-4-hydrogen --key-file ~/.credence/worker.key --max-jobs 10` *(needs `GEMINI_API_KEY` or `--model ollama/llama3.1:8b`)* | [Worker Quickstart](https://docs.credence.run/quickstart-worker) |
| **3. Host & Coordinate** | Sovereign Coordinator Node *(self-hosted)* | **< 5m** | `git clone https://github.com/artibyrd/credence.git && cd credence && just ignite && just dev` *(requires `poetry` & `just` — binds `0.0.0.0:8000`, see Node Quickstart for localhost-only/offline flags; or use Docker)* | [Node Quickstart](https://docs.credence.run/quickstart-node) |

### 1. MCP AI Assistant (<60s) — Connect Claude, Cursor, Antigravity & Cline
Give your AI assistant an in-editor **Epistemic Brake** (tools your assistant calls to fact-check sources before trusting them): `credence_check_url` (fetch & audit a URL), `credence_evaluate_text` (audit pasted text), and — for local `stdio` (editor child-process) or signed volunteer workers — `credence_verify_and_anchor` (verify & sign findings your assistant already drafted).

* **Option A — Hosted Remote (Zero Local Python, Recommended for `<60s`):** Connect directly over Streamable HTTP (`https://mcp.credence.run/mcp`, recommended) or legacy SSE — Server-Sent Events (`https://mcp.credence.run/sse`) for free full LLM audits on public URLs — see copy-paste per-IDE configs in the **[MCP Quickstart Guide](https://docs.credence.run/quickstart-mcp)**.
* **Option B — Local `stdio` (via `uvx`, for private text or your own LLM key):** Merge `"credence"` into the `"mcpServers"` object in your global IDE MCP config (see exact per-IDE file paths in the [MCP Quickstart Guide](https://docs.credence.run/quickstart-mcp)):
```json
{
  "mcpServers": {
    "credence": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/artibyrd/credence", "credence", "serve", "--mcp"],
      "env": {
        "DATABASE_URL": "sqlite+aiosqlite:///<your-home>/.credence/credence.db",
        "NODE_KEY_PATH": "<your-home>/.credence/node_identity.key"
      }
    }
  }
}
```
* **Paths:** Replace `<your-home>` with `/Users/alice` on macOS (keeping the leading `/`), `/home/alice` on Linux (keeping the leading `/`), or `C:/Users/alice` on Windows (use `/` because `\` breaks JSON; JSON does not expand `~`; Credence auto-creates missing folders). `sqlite+aiosqlite:///` is the local SQLite database URL (`aiosqlite` is bundled automatically; its 3 slashes plus a leading Unix `/` yield 4 slashes on macOS/Linux):
  - macOS / Linux: `"DATABASE_URL": "sqlite+aiosqlite:////Users/alice/.credence/credence.db"`, `"NODE_KEY_PATH": "/Users/alice/.credence/node_identity.key"`
  - Windows: `"DATABASE_URL": "sqlite+aiosqlite:///C:/Users/alice/.credence/credence.db"`, `"NODE_KEY_PATH": "C:/Users/alice/.credence/node_identity.key"`
* **Cost:** Runs in `$0.00` offline structural heuristics mode (fast surface clickbait/urgency/metadata rules) when no LLM key is set in your shell or `"env"`. Inside `"env"`, add `"CREDENCE_PROFILE": "offline"` to prevent LLM API keys already exported in your shell from being used, or add `"GEMINI_API_KEY"` for full LLM audits (never commit API keys to a repo-tracked `.cursor/mcp.json`).
* **First run & Verify:** Run `uvx --from git+https://github.com/artibyrd/credence credence --help` once in a terminal to warm the cache, then restart your IDE and ask your assistant to check any article URL with `credence_check_url`.
* **If your GUI IDE reports `uvx` not found (`ENOENT`):** Replace `"uvx"` with the full path from `which uvx` or `where.exe uvx` (using `/` on Windows).

### 2. Volunteer Worker Daemon (<2m) — Donate Compute to the Mempool
Not getting audits fast enough on fresh URLs? Connect a worker to the **mempool** (Credence's shared queue of unpaid volunteer audit jobs, called "bounties") to earn cryptographic merit badges and climb the public leaderboard (`--key-file` auto-generates your signing key if it doesn't exist yet):
```bash
# Export your Gemini API key from Google AI Studio (PowerShell: $env:GEMINI_API_KEY="..." and replace ~ with ${HOME}) and run a bounded worker
export GEMINI_API_KEY="<your-gemini-api-key>"
uvx --from git+https://github.com/artibyrd/credence credence worker --node https://credence.run --model google/gemini-4-hydrogen --key-file ~/.credence/worker.key --max-jobs 10

# Or run 100% local LLM inference via Ollama (https://ollama.com, $0.00 API spend; requires `ollama pull llama3.1:8b`)
# Runs continuously until Ctrl+C; add `--max-jobs 10` to bound it
uvx --from git+https://github.com/artibyrd/credence credence worker --node https://credence.run --model ollama/llama3.1:8b --key-file ~/.credence/worker.key
```
*(Prints your 64-character `Worker Pubkey` and `[✓] Bounty cleared` per completed job; if the queue is currently empty, it polls quietly until new URLs arrive — press `Ctrl+C` anytime; search your pubkey at [`credence.nexus#leaderboard`](https://credence.nexus#leaderboard).)* • 📖 **[Volunteer Worker Quickstart Guide](https://docs.credence.run/quickstart-worker)**

### 3. Sovereign Node & Coordinator (<5m) — Self-Hosted Full Stack
Want a **sovereign** (self-hosted, team-owned) coordinator where you control your own keys, database, and rules?
* **Prerequisites (running from source on Linux/macOS; use WSL2 or Docker on Windows):** `git`, Python 3.12+, [`poetry`](https://python-poetry.org/) (Python dependency manager), and [`just`](https://github.com/casey/just) (command runner like `make`). *(Tiers 1–2 use `uv` for zero-install CLI runs; full repo development uses `poetry` + `just`.)*
* **Network safety (`just dev`):** `just dev` binds `0.0.0.0:8000` (accessible to your whole LAN/Wi-Fi) with unauthenticated `/mcp` — meaning anyone on the same network could query cached audits or trigger LLM audits against your API key/budget. On shared Wi-Fi, use the localhost-only `127.0.0.1` command commented below instead.
* **Background loops & spend:** Enabled-by-default background loops scan starter RSS feeds (`SIFTER`) and explore linked articles when idle (`BOREDOM`), capped at `$0.105/day` (70% of the default `$0.15/day` `ECONOMY` budget — see *Operational Cost Profiles* below) if an LLM key is exported. Add `CREDENCE_SIFTER_ENABLED=false` and `CREDENCE_BOREDOM_ENABLED=false` to `.env` to disable them (see the [Sovereign Node Quickstart](https://docs.credence.run/quickstart-node)).
```bash
# Clone the repo, ignite (installs deps + Playwright headless browser for JS-heavy pages, runs preflight checks, creates .env with admin token, seeds keys/feeds), then start
git clone https://github.com/artibyrd/credence.git && cd credence
just ignite
# Optional: edit the .env created by `just ignite` before booting (e.g., to add LLM keys or disable background loops)
just dev
# On shared Wi-Fi, run localhost-only instead of `just dev`:
# poetry run credence serve --host 127.0.0.1 --port 8000
# In a second terminal (inside credence/):
#   1. Verify health: curl -fsS http://localhost:8000/health
#   2. Print your admin token: just auth-token
#   3. Open http://localhost:8000/credence.nexus/#admin (/credence.nexus/ is the embedded local UI route) and paste the token
```
* **Or run via Docker (zero local Python):** Automatically creates your key and starter feeds on first boot and defaults to `$0.00` offline heuristics when `GEMINI_API_KEY` is omitted. Add `-e CREDENCE_SIFTER_ENABLED=false -e CREDENCE_BOREDOM_ENABLED=false` to turn off enabled-by-default background RSS/curiosity loops (which otherwise crawl on boot and spend up to `$0.105/day` if an API key is passed):
```bash
mkdir -p ~/.credence-node
# Generate a strong token with `openssl rand -hex 32` (or any 64-char random string on Windows) and save it to unlock /credence.nexus/#admin
docker run -d --name credence-node -p 127.0.0.1:8000:8000 -v ~/.credence-node:/app/data -e CREDENCE_ADMIN_API_KEY="<choose-token>" ghcr.io/artibyrd/credence:latest
# Verify http://localhost:8000/health (wait ~5–10s on first boot) • Admin Deck: http://localhost:8000/credence.nexus/#admin • Logs: docker logs credence-node • Stop: docker rm -f credence-node
```
*(On Windows PowerShell, create the folder with `New-Item -ItemType Directory -Force -Path "${HOME}\.credence-node"` and replace `~` with `${HOME}` in `docker run`.)* • 📖 **[Sovereign Node Quickstart Guide](https://docs.credence.run/quickstart-node)**

---

## 🧭 Topic Index: Finding What You Need

> Looking for a specific setting, command, or concept? Browse the **[Topic Index & Cheat Sheet](https://docs.credence.run/topic-index)**:

| Topic Category | Direct Jump Links |
| :--- | :--- |
| **🚀 Getting Started** | [Graduation Path](https://docs.credence.run/quickstart) • [MCP Quickstart](https://docs.credence.run/quickstart-mcp) • [Worker Quickstart](https://docs.credence.run/quickstart-worker) • [Node Quickstart](https://docs.credence.run/quickstart-node) • [Node Germination (first-run setup)](https://docs.credence.run/protocols/node-germination-lifecycle) |
| **💻 CLI & Workstation** | [`audit`](https://docs.credence.run/walkthroughs/01-auditing-webpages-and-text) • [`tui`](https://docs.credence.run/integrations/tui-workstation) • [`digest`](https://docs.credence.run/walkthroughs/04-morning-digest-briefings) • [`sifter` (RSS scanner)](https://docs.credence.run/walkthroughs/02-zero-trust-feed-sifting) • [`quota`](https://docs.credence.run/protocols/token-governor) • [`rankings`](https://docs.credence.run/protocols/epistemic-merit-and-leaderboards) |
| **🤖 AI & MCP (FastMCP 2.0)** | [Claude Desktop Config](https://docs.credence.run/tutorials/03-claude-cursor-fastmcp) • [Cursor Setup](https://docs.credence.run/tutorials/03-claude-cursor-fastmcp) • [Antigravity Customizations & Skill Overlays (agent rules)](https://docs.credence.run/agentic/08-antigravity-customizations-and-skill-overlays) • [Antigravity SDK](https://docs.credence.run/agentic/01-antigravity-pair-programming-paradigm) • [Epistemic Brake](https://docs.credence.run/cookbooks/agentic-epistemic-brake) |
| **💰 Cost & Tokens** | [`OFFLINE` ($0.00) & `FREE` (Free-Tier)](https://docs.credence.run/protocols/token-governor) • [`BALANCED`](https://docs.credence.run/portability/gemini-economic-rationale) • [`ULTRA` (Investigative)](https://docs.credence.run/cookbooks/financial-disclosures) • [Headroom Breaker (daily spend cap)](https://docs.credence.run/protocols/token-governor) |
| **📜 Ethics & Taxonomies** | [SPJ (Society of Professional Journalists) Code](https://docs.credence.run/cookbooks/taxonomy-engineering) • [IEP (Internet Encyclopedia of Philosophy) Fallacies](https://docs.credence.run/cookbooks/taxonomy-engineering) • [Deceptive UI](https://docs.credence.run/cookbooks/taxonomy-engineering) • [Authoring YAML Rules](https://docs.credence.run/cookbooks/taxonomy-engineering) |
| **🎭 Satire & Parody** | [Poe's Law (parody vs. sincerity)](https://docs.credence.run/tutorials/02-satire-vs-disinformation) • [Satire Neutralization](https://docs.credence.run/security/satire-cloaking-defense) • [`SPJ-1.6` Satire-Cloaking Override (blocking disinformation disguised as humor)](https://docs.credence.run/security/satire-cloaking-defense) |
| **🕸️ P2P Mesh & Consensus** | [3-Node Quickstart](https://docs.credence.run/tutorials/05-mesh-quickstart) • [13-Node Chaos Lab (fault-injection testbed)](https://docs.credence.run/tutorials/06-thirteen-node-chaos-lab) • [Seed Nodes (initial bootstrap peers)](https://docs.credence.run/bootstrap-seeds) • [DNS SRV (DNS service-record) Peer Discovery](https://docs.credence.run/mesh-engineering/dns-srv-discovery) |
| **📐 Mathematical Proofs** | [Weighted Medians (outlier-resistant consensus)](https://docs.credence.run/mathematics/robust-consensus-proofs) • [The Galileo Rule (Lone Grounded Dissenter Protection)](https://docs.credence.run/mathematics/robust-consensus-proofs) • [SimHash-64 (Near-Duplicate Fingerprinting)](https://docs.credence.run/mathematics/simhash-mirror-detection) |
| **☁️ Operations & Hosting** | [Raspberry Pi Node](https://docs.credence.run/operations/raspberry-pi-homelab) • [Cloud Run ($15/mo Budget Alert)](https://docs.credence.run/deployment-cloudrun) • [Tailscale (WireGuard VPN) Mesh](https://docs.credence.run/operations/tailscale-wireguard-mesh) • [SQLite WAL (Write-Ahead Logging) Maintenance](https://docs.credence.run/operations/database-pruning-wal) |
| **🏛️ The Invariant Bible** | [Living Canon of System Invariants (non-negotiable guarantees)](https://docs.credence.run/invariants) |

---

## 🎯 4 Ways to Use Credence

Core auditing, inspection, and verification workflows are shared across 4 distinct interfaces (CLI, MCP, and TUI support full interactive auditing; the zero-build [plain HTML/JS, no npm build step] Web Report Viewer provides read-only receipt inspection and browser-side Ed25519 signature verification):

### 1. 🖥️ Terminal Command Line (CLI)
Run fast audits via `uvx` (or bare `credence` after `uv tool install`, or `poetry run credence` inside a cloned repo), optionally pipe JSON into `jq`, and enforce quality gates in GitHub Actions.
* **Extraction & LLM keys:** URL fetching uses standard HTTP(S) HTML parsing by default (no headless Chromium browser needed). With no key set, `credence audit` falls back to `$0.00` offline structural heuristics.
  - **Cloud APIs:** Export `GEMINI_API_KEY`, `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, or `DEEPSEEK_API_KEY`.
  - **Local Ollama (`$0.00` API spend):** Export `CREDENCE_LLM_PROVIDER=ollama`, `OLLAMA_HOST=http://localhost:11434`, and `OLLAMA_MODEL=llama3.1:8b` (raw tag without the `ollama/` prefix used by `credence worker`).
* **Database location:** Audits save to `./data/credence.db` and `./data/node_identity.key` in your current folder — export `DATABASE_URL` (e.g., `sqlite+aiosqlite:////Users/alice/.credence/credence.db`) and `NODE_KEY_PATH` outside your repo if you don't want a `data/` folder inside a Git repository.

```bash
uvx --from git+https://github.com/artibyrd/credence credence audit https://example.com
# Optional: pipe JSON through jq (install jq separately if not on your PATH)
uvx --from git+https://github.com/artibyrd/credence credence audit https://example.com --format json | jq .suspicion_score

# Export the exact URL you audited above as a canonical (RFC 8785 deterministic JSON) signed .credence.json receipt and verify it offline
uvx --from git+https://github.com/artibyrd/credence credence export https://example.com --format json -o report.credence.json
uvx --from git+https://github.com/artibyrd/credence credence verify report.credence.json
# -> ✅ VERIFICATION RESULT: AUTHENTIC (Ed25519 & RFC 8785 Verified)
```
Key JSON fields returned from an **LLM-evaluated** audit (with no API key or Ollama configured, zero-key offline heuristics only flag surface clickbait/urgency patterns capped at `confidence_score <= 0.25`, so normal articles may return `0.0` / `CLEAN`; full `--format json` output also includes `confidence_score`, `node_pubkey`, and `node_signature`):
```json
{ "url": "https://example.com/claim", "suspicion_score": 42.5, "classification": "SUSPICIOUS", "violations": [{ "rule_id": "SPJ-1.2", "quote_or_element": "exact verbatim text from the page" }] }
```

### 2. ⚡ AI Assistant Integration (MCP / FastMCP 2.0)
Give Claude Desktop, Cursor, Antigravity, and Cline standard MCP tools to evaluate claims over local `stdio` (editor child process), hosted Streamable HTTP (`/mcp`, recommended), or legacy SSE — Server-Sent Events (`/sse`) — see the `mcpServers` config in [Tier 1 above](#1-mcp-ai-assistant-60s--connect-claude-cursor-antigravity--cline) or the full [MCP Quickstart Guide](https://docs.credence.run/quickstart-mcp).

Hosted mode checks the shared cache first and waits up to 25 seconds for active volunteer workers on cache misses before evaluating the article itself using its own configured LLM or offline heuristics (interactive hosted-MCP users should stick to `credence_check_url` and `credence_evaluate_text`). Local `stdio` mode (and advanced remote callers that sign requests with an Ed25519 worker key) also support cryptographically signed anchoring (saving agent-verified findings via `credence_verify_and_anchor`).

### 3. 📟 Interactive Terminal Workstation (Textual TUI)
Full-screen 9-tab dashboard with keyboard navigation (`1`–`9` to switch tabs, `q` or `Ctrl+C` to quit), live citation highlight inspector, taxonomy explorer, and token quota monitors (reads `data/credence.db` by default; set `DATABASE_URL="sqlite+aiosqlite:////abs/path/to/.credence/credence.db"` if inspecting a custom MCP database):
```bash
uvx --from git+https://github.com/artibyrd/credence credence tui
```

### 4. 🌐 Browser Web Report Viewer
Browse public catalog receipts or drag-and-drop your own locally exported `.credence.json` files to inspect and cryptographically verify them directly in your browser:
- Public Report Viewer: [`https://credence.report/viewer.html`](https://credence.report/viewer.html)
- Main Hub: [`https://credence.run`](https://credence.run)

---

## 💡 How It Works: The 4 Core Principles

1. **Zero Fabricated Citations (Verbatim Grounding, $G=1.00$)**: Every single violation reported must cite an exact verbatim quote (`quote_or_element`) from the source text (100% verbatim grounding ratio, $G=1.00$). If an AI cannot quote the exact sentence, the finding is discarded.
2. **Standardized Ethics & Logic Rules**: Content is audited against established, open taxonomies:
   - **SPJ (Society of Professional Journalists) Ethics**: Unnamed sources, unverified allegations, conflicts of interest.
   - **IEP (Internet Encyclopedia of Philosophy) Logical Fallacies**: Ad Hominem, Straw Man, False Dilemma, Circular Reasoning.
   - **Deceptive Patterns**: Urgency countdowns, confirmshaming (guilt-tripping opt-out buttons), hidden terms (HTML markup patterns in standard HTTP(S) mode; full JS-rendered widgets when Playwright headless Chromium is installed).
3. **Poe's Law & Satire Awareness**: Under *Poe's Law* (the internet rule that parody is easily mistaken for sincerity), suspicion scores run from `0.0` to `100.0` (`0–15` `CLEAN`, `>15–40` `LOW_SUSPICION`, `>40–70` `SUSPICIOUS`, `>70–100` `DECEPTIVE`, plus `SATIRE_PARODY`). Genuine satire (*The Onion*, *The Babylon Bee*) is classified as `SATIRE_PARODY` with a neutral `0.0 / 100.0` score so humor isn't penalized while downstream AI agents still distinguish parody from literal fact; cloaked disinformation (defamation disguised as humor) is stopped.
4. **Cryptographic Proofs**: Evaluations are signed with an Ed25519 digital signature keypair into RFC 8785 canonical JSON (deterministic JSON formatting so signatures verify reliably anywhere). Anyone can verify that the audit hasn't been modified.

---

## 💰 Operational Cost Profiles

Credence adapts to your budget with preconfigured profiles (and supports any major LLM provider or local Ollama endpoint). Select any of the five profiles via `CREDENCE_PROFILE` (`offline`, `free`, `economy`, `balanced`, `ultra`) and inspect live spend via `uvx --from git+https://github.com/artibyrd/credence credence quota status` (export `DATABASE_URL` first if inspecting your MCP database at `~/.credence/credence.db`; without an API key, Credence falls back to `OFFLINE` heuristics automatically):

| Profile | Primary Engine | Reasoning / Thinking Budget *(extra LLM reasoning tokens per audit)* | Daily Limit / Spend Cap | Best For |
| :--- | :--- | :--- | :--- | :--- |
| **`OFFLINE`** | Deterministic Structural Heuristics (local rule-based scoring, zero LLM API calls; confidence `<= 0.25`) | 0 tokens (no LLM) | **$0.00 / day** (zero LLM API calls) | Guaranteed zero-API fallback & air-gapped pipelines *(on a Sovereign Node, combine with `MESH_ENABLED=false` and sifter/boredom `=false` for zero outbound traffic — see Node Quickstart)* |
| **`FREE`** | Gemini Free Tier (intended for free-tier Gemini keys; offline fallback if no key) | 0 thinking tokens (minimal reasoning) | **250k tokens / day** (`$0.00` target; cannot disable billing on a paid key — use `OFFLINE` for strict zero spend) | Free-tier LLM trials & CI/CD |
| **`ECONOMY`** *(Default)* | Configured Cloud or Local LLM | 512 – 1,024 tokens | **$0.15 / day** | Conservative daily news & developer workflows |
| **`BALANCED`** | Primary + Escalation LLM *(automatic stronger follow-up pass when uncertain)* | 2,048 – 4,096 tokens | **$0.50 / day** | Standard daily news, RSS sifting, ambiguity escalation |
| **`ULTRA`** | High-reasoning LLM | 8,192 – 16,384 tokens | **$5.00 / day** | Deep investigative 10-K (annual corporate financial) & legal filings |

> **CLI `--profile` Note:** `credence audit --profile` accepts the 3 primary presets (`free`, `balanced`, `ultra`); to force `offline` (or `economy` to override another exported preset) when API keys are set, set `CREDENCE_PROFILE=offline` (macOS/Linux: `CREDENCE_PROFILE=offline uvx --from git+https://github.com/artibyrd/credence credence audit <url>`; Windows PowerShell: `$env:CREDENCE_PROFILE="offline"; uvx --from git+https://github.com/artibyrd/credence credence audit <url>; Remove-Item Env:CREDENCE_PROFILE` so it does not persist for the rest of your shell session).

> 🛡️ **Headroom Circuit Breaker:**
> - `MAX_DAILY_BUDGET_USD` overrides the active profile's daily cap for CLI, MCP, and Sovereign Nodes (volunteer workers bound volume via `--max-jobs` instead; manage caps in the [Token Governor](https://docs.credence.run/protocols/token-governor)).
> - On any paid daily budget, Credence pauses autonomous background LLM calls once 30% headroom remains and switches them to offline heuristics (e.g., on `ECONOMY`'s default `$0.15/day`, background loops pause at `$0.105` spent so `$0.045` stays reserved for active requests and interactive sessions; local Ollama and `OFFLINE` incur zero API spend).

---

## 🛠️ Developer Task Runner (`Justfile`)

After cloning this repository and installing [`poetry`](https://python-poetry.org/), [`just`](https://github.com/casey/just), and (for local mesh clusters) [Docker](https://docs.docker.com/get-docker/), run standard tasks from the repo root *(if you already ran `just ignite` in Tier 3, `just setup` and `just preflight` are already done)*:

```bash
# Install project virtualenv + Playwright headless browser, then verify developer dependencies
just setup
just preflight

# Run the hermetic (100% offline, self-contained) unit test suite
just test

# Check lint & types, then auto-format code
just lint
just format

# Run the Golden 12 (12 test articles with known expected scores to verify scoring accuracy offline)
just benchmark

# Launch and tear down the local Docker P2P mesh cluster
just mesh-cluster-up
just mesh-cluster-down
```
*(See the [3-Node Mesh Quickstart](https://docs.credence.run/tutorials/05-mesh-quickstart) for local mesh cluster ports and dashboard URLs.)*

---

## 📚 Complete Documentation & Deep References

- 📘 **[Documentation Portal](https://docs.credence.run)**: Interactive docs with zero npm build requirements.
- 📘 **[Topic Index & Cheat Sheet](https://docs.credence.run/topic-index)**: Categorized fast lookup for all commands and concepts.
- 📘 **[The Invariant Bible](https://docs.credence.run/invariants)**: Living canon of architectural, mathematical, and security invariants (non-negotiable system guarantees).
- 🧩 **[Optional Contributor Workflow Suite: Antigravity Customizations & Skill Overlays](https://docs.credence.run/agentic/08-antigravity-customizations-and-skill-overlays)**: Optional developer workflow plugins and repo-specific AI coding agent instructions (not required to run Credence), compatible with Google Antigravity, Claude Code, Cursor, and Codex via `.agents/overrides/`.
- 📘 **[Adversarial Threat Model FAQ](https://docs.credence.run/faq-adversarial-defense)**: Red team (adversarial security) analysis, prompt injection defense, and SSRF (Server-Side Request Forgery — blocking requests to internal/private IPs) guards.
- 📘 **[Mathematics of Robust Consensus](https://docs.credence.run/mathematics/robust-consensus-proofs)**: Weighted medians (outlier-resistant consensus scores) and The Galileo Rule (protecting lone grounded dissenters).
- 📘 **[Cloud Run Deployment Guide](https://docs.credence.run/deployment-cloudrun)**: Terraform (Infrastructure-as-Code) production setup with $15/mo Google Cloud Platform (GCP) billing budget alert.

---

## 📄 License

MIT License © 2026 Credence Network Contributors.
