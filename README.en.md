# OmyDs

[简体中文](README.md) · English

OmyDs is a Linux terminal AI assistant with saved conversations, shared memory, workspace file tools, webpage reading and shell commands.

## Install and launch

Install uv and configure a tool-capable model API. OmyDs uses Python 3.11 or later. Isolated shell commands require bubblewrap. Host commands require setpriv from util-linux.

Run once from the project directory:

```sh
uv sync --locked
mkdir -p ~/.local/bin
chmod +x bin/omyds
ln -s "$PWD/bin/omyds" ~/.local/bin/omyds
```

On first use, copy `config.example.toml` to `config.toml` beside it and enter the API endpoint, model and key. Existing installations can reuse their configuration. Add `~/.local/bin` to PATH (in fish, run `fish_add_path ~/.local/bin`). Launch with `omyds` from any directory, or use `uv run OmyDs` during development.

## Everyday use

Press Enter to start a chat or type s to select a saved one. In chat, Enter sends, Alt+Enter inserts a newline, F1 opens help and F2 opens settings. The menu shows permissions, network access and the active workspace. The initial workspace is the project's sandbox directory. Select another directory in settings.

The assistant can read small files directly or delegate searches and multi-file reading. Enable web access to read a supplied public URL. Use `/image PATH` to send a selected workspace image to a vision model. Model requests send the relevant content to your configured API service.

## Data and upgrades

Sessions live in `~/.omyds/sessions/`, shared memory in `~/.omyds/memory.md`, and command history in `~/.omyds_history`. Launches under the same user account share those paths. Preserve the project's `config.toml`, optional `agent.md` and sandbox files when upgrading. Recreate the launcher link if you move the project.

Released under the [MIT License](LICENSE).
