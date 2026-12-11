# cgo

[![CI](https://github.com/nickbeentjes/cgo/actions/workflows/ci.yml/badge.svg)](https://github.com/nickbeentjes/cgo/actions/workflows/ci.yml)

Jump between [Claude Code](https://claude.com/claude-code) projects from one terminal picker.

## What it does

`cgo` scans a directory tree (your home directory by default) for projects with
Claude Code activity, shows them in a scrollable list, and launches `claude` in
the one you pick. If the project has saved conversations, `claude` is started
with `--continue`; otherwise it starts a fresh session.

```
  cgo — Claude Code project navigator
  ~/code/my-api
  ~/code/my-app ✦
  ~/work/backend-service
  ~/work/mobile-app ✦

  ↑↓ navigate   enter launch   / filter   c clone   r rescan   q quit   [1/4]
```

(`✦` marks projects that contain a `.planning/` directory, as created by the GSD workflow.)

## Install

Requirements: Python 3.9 or newer (standard library only, no dependencies), the
`claude` CLI on your `PATH`, and `git` if you use clone mode. macOS or Linux;
the script uses `curses`, which the standard Windows Python build does not include.

```sh
git clone https://github.com/nickbeentjes/cgo.git && cd cgo && ./install.sh
```

`install.sh` copies the single `cgo` script to `~/.local/bin` (set
`CGO_INSTALL_DIR` to install somewhere else). Or do the same by hand:

```sh
mkdir -p ~/.local/bin
cp cgo ~/.local/bin/cgo
chmod +x ~/.local/bin/cgo
```

## Usage

```sh
cgo              # open the picker
cgo --list       # print the discovered project directories and exit
cgo --rescan     # ignore the cached project list and scan again
cgo --version
cgo --help
```

| Key | Action |
|-----|--------|
| `↑` / `↓` or `k` / `j` | Move the selection |
| `PgUp` / `PgDn`, `Home` / `End` | Move by a page / to the first or last project |
| `Enter` | Launch `claude` in the selected project |
| `/` | Filter the list as you type (`Enter` keeps the filter, `Esc` clears it) |
| `c` | Clone a GitHub repo and open it |
| `r` | Rescan |
| `q` / `Esc` | Quit |

### Clone mode (`c`)

Press `c`, then enter one of:

- `MyRepo` — clones `<your GitHub user>/MyRepo` (see `CGO_GITHUB_USER` below)
- `otheruser/MyRepo` — clones another user's repo
- a full URL starting with `https://`, `ssh://` or `git@`

Short names are cloned over SSH (`git@github.com:user/repo.git`); enter an
`https://` URL to clone over HTTPS. The repo is cloned into the clone directory
under its own name, and a fresh `claude` session is started in it.

The input is validated before `git` runs: names starting with `-`, whitespace,
shell metacharacters, path traversal, and other git transports (`ext::`,
`file://`, `http://`, local paths) are rejected, an existing destination is
never overwritten, and the URL is passed to `git clone` after `--`. Cloning
does not prompt for HTTPS credentials (`GIT_TERMINAL_PROMPT=0`) and is given up
after 120 seconds.

## Configuration

Every setting is optional. Each can be given as a command-line flag or an
environment variable; the flag wins, and an empty variable counts as unset.

| Flag | Environment variable | Default | Purpose |
|------|----------------------|---------|---------|
| `--search-root DIR` | `CGO_SEARCH_ROOT` | your home directory | Directory tree to scan for projects |
| `--clone-dir DIR` | `CGO_CLONE_DIR` | `~/code` | Where cloned repos are placed |
| `--github-user USER` | `CGO_GITHUB_USER` | `git config github.user`, else `gh api user --jq .login` | GitHub user for short repo names in clone mode |
| `--claude-bin PATH` | `CGO_CLAUDE_BIN` | `claude` found on `PATH` | The `claude` executable to launch |
| `--dangerously-skip-permissions` | `CGO_SKIP_PERMISSIONS` (`1`/`true`/`yes`/`on`) | off | Pass `--dangerously-skip-permissions` to `claude` (see below) |

Notes:

- The GitHub user is only looked up when you enter a short repo name in clone
  mode and none is configured. `gh api user` contacts GitHub and is limited to
  10 seconds. If no user can be determined, cgo asks you to enter `user/repo`.
- If `claude` cannot be found, cgo exits with an error instead of opening the picker.
- `~/code` does not need to exist; `git clone` creates it.

Example for `~/.zshrc`:

```sh
export CGO_CLONE_DIR="$HOME/src"
export CGO_GITHUB_USER="yourname"
```

### Skipping permission prompts (opt-in)

By default cgo starts `claude` normally, so Claude Code asks before it edits
files or runs commands. With `--dangerously-skip-permissions` (or
`CGO_SKIP_PERMISSIONS=1`) cgo passes Claude Code's flag of the same name, and
**Claude then runs tools — shell commands, file edits, network access — without
asking you first**, in whichever project you pick, including a repo you have
just cloned.

Only enable it for projects whose contents you trust, ideally inside a sandbox,
container or VM without access to credentials you care about. A repository can
contain instructions aimed at the model (prompt injection), and with prompts
disabled nothing stops them from being acted on. While the option is on, the
picker shows `permission prompts OFF` in its header.

## How it finds projects

cgo walks the search root, at most 8 directory levels deep, without following
symlinks. A directory is listed if any of these is true:

- Claude Code has a saved session for it (a folder with `.jsonl` transcripts in `~/.claude/projects/`)
- it contains a `.claude/` directory
- it contains a `CLAUDE.md` file

Not scanned or listed:

- `~/.claude` itself (the per-user configuration directory)
- directories named `node_modules`, `.git`, `Library`, `DerivedData`, `Pods`, `.npm` or `__pycache__`
- anything nested inside a project that has a `.planning/` directory (GSD worktrees and workspaces)

Session folders are matched by name. Claude Code's naming replaces every
non-alphanumeric character with `-`, so two paths that differ only in such
characters (`~/a-b` and `~/a/b`) cannot be told apart, and one can be listed
because of the other's sessions.

The result is cached in `~/.cache/cgo/projects.txt` for one hour, per search
root. Press `r` or run `cgo --rescan` to rescan sooner.

## Development and testing

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/ruff check . && .venv/bin/ruff format --check .
.venv/bin/pytest
```

What is tested, and what is not:

- The unit tests cover the non-interactive logic: configuration resolution,
  project discovery and caching, construction of the `claude` and `git clone`
  commands, and clone-input validation. They run against temporary directories
  and stub out process creation; they never run `claude` or `git` and do not
  use the network.
- The curses UI (drawing and key handling) has **no automated tests**. It is
  checked by hand.
- CI (`.github/workflows/ci.yml`) runs ruff and the unit tests on Linux
  (Python 3.9 and 3.14) and macOS (Python 3.14). cgo is developed and used on
  macOS; the interactive UI has not been exercised on Linux.

## License

[MIT](LICENSE)
