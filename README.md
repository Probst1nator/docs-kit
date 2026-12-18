# docs-kit

[![cli-tools-kit compatible](https://raw.githubusercontent.com/Probst1nator/cli-tools-kit/main/assets/badge.svg)](https://github.com/Probst1nator/cli-tools-kit)

Installs with [cli-tools-kit](https://github.com/Probst1nator/cli-tools-kit):
`python3 main.py --install` adds the `docs-kit` command and its Claude Code skill,
and any installer built on the kit lists it.

Offline search over the official documentation of AI providers, for people and for
coding agents.

It downloads the text files of each source below, splits it into pages and sections and
indexes them with SQLite FTS5 (BM25 ranking). No API key, no embeddings, no
dependencies beyond Python 3.9+ with FTS5.

## Sources

Model providers first, then hosting and routing services, then the protocol, then
the documents on how two models should behave, then terms of use and privacy policies.

| Source | Documentation | File |
|---|---|---|
| `claude-api` | Anthropic: Claude API | https://platform.claude.com/llms-full.txt |
| `claude-code` | Anthropic: Claude Code | https://code.claude.com/docs/llms-full.txt |
| `openai` | OpenAI | https://developers.openai.com/llms-full.txt |
| `gemini` | Google: Gemini API and AI Studio | https://ai.google.dev/gemini-api/docs/llms-full.txt |
| `google-adk` | Google: Agent Development Kit | https://adk.dev/llms-full.txt |
| `meta` | Meta: Model API, Muse and open-weight models | https://dev.meta.ai/llms.txt |
| `mistral` | Mistral | https://docs.mistral.ai/llms-full.txt |
| `xai` | xAI (Grok) | https://docs.x.ai/llms-full.txt |
| `openrouter` | OpenRouter | https://openrouter.ai/docs/llms-full.txt |
| `together` | Together AI | https://docs.together.ai/llms-full.txt |
| `groq` | Groq | https://console.groq.com/llms-full.txt |
| `ollama` | Ollama | https://docs.ollama.com/llms-full.txt |
| `mcp` | Model Context Protocol | https://modelcontextprotocol.io/llms-full.txt |
| `claude-constitution` | [Claude's Constitution](https://www.anthropic.com/constitution) | https://raw.githubusercontent.com/anthropics/claude-constitution/main/20260120-constitution.md |
| `openai-model-spec` | [OpenAI Model Spec](https://model-spec.openai.com/) | https://raw.githubusercontent.com/openai/model_spec/main/model_spec.md |
| `ai-terms` | [Open Terms Archive](https://opentermsarchive.org/): terms of use and privacy policies of AI services | https://github.com/OpenTermsArchive/genai-contrib-versions |
| `github-policies` | GitHub: terms of service, privacy statement and other site policies | https://github.com/github/site-policy |

`meta` publishes no full-text file, so `sync` downloads the Markdown pages its index links.

`ai-terms` and `github-policies` are GitHub repositories. `sync` downloads each as one
archive and indexes its Markdown files. docs-kit keeps only the current text. Earlier
versions are in each repository's history.

Not included, because no full-text file was found on 2026-12-16: Microsoft Learn and
Azure, DeepSeek and Cohere. Microsoft and Cohere publish `llms.txt` indexes that docs-kit
does not follow yet.

A full sync takes about 450 MB of disk. `sync claude-api gemini` downloads only those.

```bash
python3 main.py sync
python3 main.py search prompt caching ttl
python3 main.py show 1234
```

| Command | What it does |
|---|---|
| `sync [SOURCE ...] [--force]` | download and index; unchanged files are skipped |
| `search WORDS [-s SOURCE] [-n N] [--json]` | ranked sections, each with an ID |
| `show ID` | the whole page of a hit |
| `sources` | page count and last sync per source |

`python3 main.py --install` adds the `docs-kit` command and a Claude Code skill
(needs `cli-tools-kit`). The index is in `~/.local/share/docs-kit/`, or
`$DOCS_KIT_HOME`.

The repository contains no documentation text. The pages belong to their providers;
you download your own copy.
