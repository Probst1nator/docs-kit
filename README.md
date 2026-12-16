# docs-kit

Offline search over the official documentation of the Claude API, Claude Code, the
Model Context Protocol and OpenAI, for people and for coding agents.

It downloads each provider's `llms-full.txt`, splits it into pages and sections and
indexes them with SQLite FTS5 (BM25 ranking). No API key, no embeddings, no
dependencies beyond Python 3.9+ with FTS5.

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
