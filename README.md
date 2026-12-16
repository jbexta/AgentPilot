<h1 align="center">Agent Pilot</h1>

<p align="center">
  <b>The Everything App</b><br>
  A self-modifying application powered by AI agents and workflows.<br>
  Built with a modular, extensible plugin system with a schema-driven UI.<br>
  Ships with prebuilt plugins and workflows ready to use and customize.<br>
</p>

<p align="center">
  <img src="docs/demo.png" width="600px" alt="Agent Pilot" />
</p>

<p align="center">
  <a href="https://discord.gg/ge2ZzDGu9e"><img src="https://img.shields.io/discord/1169291612816420896?style=flat&label=Discord" alt="Discord"></a>
  <a href="https://twitter.com/AgentPilotAI"><img src="https://img.shields.io/twitter/follow/AgentPilotAI" alt="Twitter"></a>
  <a href="https://github.com/jbexta/AgentPilot/blob/master/LICENSE"><img src="https://img.shields.io/badge/license-AGPL--3.0-blue" alt="License"></a>
</p>

## ✨ Features

- **Projects** — Create projects driven by any AI agent, with chats organized per project. Use any item from your block library in your Agent's context for dynamic or grounded context.
- **Live modification** — The running application *is itself* a project and can be modified by an Agent, with changes reflected instantly and no restart needed. (Opt-in, disabled by default)
- **Workflow engine** — Design modular, nestable AI workflows in a visual graph editor and execute them with granular, branching control for flexible interactions and iterative refinement.
- **Tasks** — Scheduled & recurring workflows with a customizable template wrapper and natural language based expressions of time.
- **Block library** — Manage reusable workflows as blocks. Drop them into any workflow, or reference them inside templated text (like a system message) with `{{ block_name }}`. Jinja2 is built in with support for loops within the template.
- ** Telephony ** — Connect live agents to phone calls through a provider like Twilio or Telnyx.
- **Files** — File explorer with integrated VCS, file previews and integrated studio.
- **Studios** — Collection of studios that can modify files. Includes a text editor, layer based image editor and an audio/video editor. Editor can be initialized from the file previews.
- **Slopify** — AI Music streaming & generation.

## 🌍 Languages

45 languages are supported. Others can be added with an agent!

🇬🇧 English · 🇮🇩 Bahasa Indonesia · 🇧🇦 Bosanski · 🇦🇩 Català · 🇨🇿 Čeština · 🇲🇪 Crnogorski · 🇩🇰 Dansk · 🇩🇪 Deutsch · 🇪🇪 Eesti · 🇪🇸 Español · 🇫🇷 Français · 🇮🇪 Gaeilge · 🇭🇷 Hrvatski · 🇮🇸 Íslenska · 🇮🇹 Italiano · 🇱🇻 Latviešu · 🇱🇺 Lëtzebuergesch · 🇱🇹 Lietuvių · 🇭🇺 Magyar · 🇲🇹 Malti · 🇳🇬 Naijá · 🇳🇱 Nederlands · 🇳🇴 Norsk · 🇵🇱 Polski · 🇵🇹 Português · 🇷🇴 Română · 🇨🇭 Rumantsch · 🇦🇱 Shqip · 🇸🇰 Slovenčina · 🇸🇮 Slovenščina · 🇫🇮 Suomi · 🇸🇪 Svenska · 🇻🇳 Tiếng Việt · 🇹🇷 Türkçe · 🇬🇷 Ελληνικά · 🇧🇾 Беларуская · 🇧🇬 Български · 🇲🇰 Македонски · 🇷🇺 Русский · 🇷🇸 Српски · 🇺🇦 Українська · 🇵🇰 اردو · 🇸🇦 العربية · 🇨🇳 中文 · 🇯🇵 日本語 · 🇭🇰 粵語

> **Note:** API keys are required for model providers. Harnesses can be used with a subscription plan. Local models are not supported yet (except through a LiteLLM proxy).

## 🚀 Quickstart

### Download

Binaries for 0.6.0 are not available yet, see instructions to [build from source](docs/how_to_build.md)

Live app modification is currently only available if running from source.

> **Tip:** You can migrate your database to the new version by replacing the executable before launching.

## 📚 Documentation
[User guide](docs/how_to_build.md)
[GUI Architecture](docs/gui_architecture.md)
[Module documentation](docs/modules.md)
[Creating a plugin](docs/plugins.md)

## 🔌 Plugins

A plugin is a collection of modules bundled together in the `src/plugins` directory. Keeping all modules for a feature or integration in one place makes development and maintenance easier. Plugins are automatically discovered and loaded at startup, and every module inside a plugin is registered and made available in the app.

### Included plugins
- **[Workflows](src/plugins/workflows)** &mdash; Core AI workflow engine
- **[Projects](src/plugins/projects)** &mdash; Project modification using AI Agents
- **[Tasks](src/plugins/tasks)** &mdash; Scheduled & recurring workflows
- **[Studio](src/plugins/studio)** &mdash; Creative studio with Gen AI capabilities
- **[Files](src/plugins/files)** &mdash; File explorer with an optional AI agent
- **[Slopify](src/plugins/slopify)** &mdash; AI Music streaming & generation
- **[Finance](src/plugins/finance)** &mdash; Financial data, portfolio analysis & automation

## 🔗 Integrations

### Harnesses
- **[Claude Code](src/plugins/claude_code)**
- **[Codex](src/plugins/codex)**
- **[Grok Build](src/plugins/grok)**
- **[Muse Code](src/plugins/muse_code)**
- ~~**[Gemini CLI](src/plugins/gemini_cli)**~~

### Model Providers
- **[LiteLLM](src/plugins/workflows/providers/litellm.py)**  (For security, LiteLLM is vendored)
- **[FalAI](src/plugins/workflows/providers/fal.py)**
- **[Replicate](src/plugins/workflows/providers/replicate.py)**
- **[Wavespeed](src/plugins/workflows/providers/wavespeed.py)**

### Telephony Providers
- **[Telnyx](src/plugins/telephony/carriers/telnyx.py)**
- **[Twilio](src/plugins/telephony/carriers/twilio.py)**

### Database Connectors
- **[SQLite](src/core/connectors/sqlite.py)**
- **[MySQL](src/plugins/mysql/connectors/mysql.py)**
- **[PostgreSQL](src/plugins/postgresql/connectors/postgres.py)**

## 🤝 Contributing

Contributions are welcome. Please feel free to submit a pull request.

## 📄 License

[AGPL-3.0](LICENSE)