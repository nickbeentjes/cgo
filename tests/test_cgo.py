"""Unit tests for cgo's non-interactive logic. The curses UI is not covered."""

import os
import subprocess
import time
from pathlib import Path

import pytest


def make_project(root: Path, relative: str, marker: str = "CLAUDE.md") -> Path:
    project = root / relative
    project.mkdir(parents=True, exist_ok=True)
    if marker.endswith("/"):
        (project / marker).mkdir(exist_ok=True)
    else:
        (project / marker).write_text("")
    return project


def add_session(cgo, home: Path, project: Path, transcripts: int = 1) -> Path:
    session_dir = home / ".claude" / "projects" / cgo.encode_project_path(project)
    session_dir.mkdir(parents=True, exist_ok=True)
    for i in range(transcripts):
        (session_dir / f"{i}.jsonl").write_text("{}\n")
    return session_dir


def config_from(cgo, argv=(), env=None):
    return cgo.resolve_config(cgo.parse_args(list(argv)), {} if env is None else env)


class FakeRun:
    """Stand-in for subprocess.run that records calls and replays results."""

    def __init__(self, results):
        self.results = results  # maps argv[0] -> CompletedProcess or exception
        self.calls = []

    def __call__(self, cmd, **kwargs):
        self.calls.append((cmd, kwargs))
        result = self.results[cmd[0]]
        if isinstance(result, BaseException):
            raise result
        return result


def completed(returncode=0, stdout="", stderr=""):
    return subprocess.CompletedProcess([], returncode, stdout, stderr)


# ── Configuration ───────────────────────────────────────────────────────────


class TestConfig:
    def test_defaults_are_derived_from_home(self, cgo, home):
        config = config_from(cgo)
        assert config.search_root == home
        assert config.clone_dir == home / "code"
        assert config.github_user == ""
        assert config.claude_bin == ""
        assert config.skip_permissions is False

    def test_environment_variables(self, cgo, home, tmp_path):
        root = tmp_path / "projects"
        root.mkdir()
        config = config_from(
            cgo,
            env={
                "CGO_SEARCH_ROOT": str(root),
                "CGO_CLONE_DIR": str(tmp_path / "clones"),
                "CGO_GITHUB_USER": "octocat",
                "CGO_CLAUDE_BIN": "/opt/claude",
                "CGO_SKIP_PERMISSIONS": "1",
            },
        )
        assert config.search_root == root.resolve()
        assert config.clone_dir == (tmp_path / "clones").resolve()
        assert config.github_user == "octocat"
        assert config.claude_bin == "/opt/claude"
        assert config.skip_permissions is True

    def test_flags_override_environment(self, cgo, tmp_path):
        from_env = tmp_path / "env"
        from_flag = tmp_path / "flag"
        from_env.mkdir()
        from_flag.mkdir()
        config = config_from(
            cgo,
            [
                "--search-root", str(from_flag),
                "--clone-dir", str(from_flag / "clones"),
                "--github-user", "flag-user",
                "--claude-bin", "flag-claude",
            ],
            env={
                "CGO_SEARCH_ROOT": str(from_env),
                "CGO_CLONE_DIR": str(from_env / "clones"),
                "CGO_GITHUB_USER": "env-user",
                "CGO_CLAUDE_BIN": "env-claude",
            },
        )  # fmt: skip
        assert config.search_root == from_flag.resolve()
        assert config.clone_dir == (from_flag / "clones").resolve()
        assert config.github_user == "flag-user"
        assert config.claude_bin == "flag-claude"

    def test_empty_environment_variable_counts_as_unset(self, cgo, home):
        config = config_from(cgo, env={"CGO_SEARCH_ROOT": "", "CGO_CLONE_DIR": ""})
        assert config.search_root == home
        assert config.clone_dir == home / "code"

    def test_tilde_is_expanded(self, cgo, home):
        (home / "work").mkdir()
        config = config_from(cgo, env={"CGO_SEARCH_ROOT": "~/work", "CGO_CLONE_DIR": "~/src"})
        assert config.search_root == home / "work"
        assert config.clone_dir == home / "src"

    def test_missing_search_root_is_an_error(self, cgo, tmp_path):
        with pytest.raises(cgo.ConfigError, match="not a directory"):
            config_from(cgo, ["--search-root", str(tmp_path / "nope")])

    @pytest.mark.parametrize("user", ["-evil", "a/b", "has space", "trailing-", "x;y"])
    def test_invalid_github_user_is_an_error(self, cgo, user):
        with pytest.raises(cgo.ConfigError, match="GitHub user"):
            config_from(cgo, env={"CGO_GITHUB_USER": user})

    def test_skip_permissions_is_off_by_default(self, cgo):
        assert config_from(cgo).skip_permissions is False

    def test_skip_permissions_flag(self, cgo):
        assert config_from(cgo, ["--dangerously-skip-permissions"]).skip_permissions is True

    @pytest.mark.parametrize("value", ["1", "true", "TRUE", "yes", "on", " 1 "])
    def test_skip_permissions_env_truthy(self, cgo, value):
        assert config_from(cgo, env={"CGO_SKIP_PERMISSIONS": value}).skip_permissions is True

    @pytest.mark.parametrize("value", ["", "0", "false", "no", "off", "OFF"])
    def test_skip_permissions_env_falsy(self, cgo, value):
        assert config_from(cgo, env={"CGO_SKIP_PERMISSIONS": value}).skip_permissions is False

    def test_skip_permissions_env_rejects_unknown_values(self, cgo):
        with pytest.raises(cgo.ConfigError, match="CGO_SKIP_PERMISSIONS"):
            config_from(cgo, env={"CGO_SKIP_PERMISSIONS": "maybe"})

    def test_version_flag(self, cgo, capsys):
        with pytest.raises(SystemExit) as excinfo:
            cgo.parse_args(["--version"])
        assert excinfo.value.code == 0
        assert capsys.readouterr().out.strip() == f"cgo {cgo.__version__}"


class TestClaudeBinary:
    def test_found_on_path(self, cgo, monkeypatch):
        monkeypatch.setattr(cgo.shutil, "which", lambda name: f"/somewhere/{name}")
        assert cgo.resolve_claude_bin() == "/somewhere/claude"

    def test_not_on_path_is_a_clear_error(self, cgo, monkeypatch):
        monkeypatch.setattr(cgo.shutil, "which", lambda name: None)
        with pytest.raises(cgo.ConfigError, match="not found on PATH") as excinfo:
            cgo.resolve_claude_bin()
        assert "CGO_CLAUDE_BIN" in str(excinfo.value)

    def test_override_must_be_executable(self, cgo, tmp_path):
        binary = tmp_path / "my-claude"
        binary.write_text("#!/bin/sh\n")
        with pytest.raises(cgo.ConfigError, match="not executable"):
            cgo.resolve_claude_bin(str(binary))
        binary.chmod(0o755)
        assert cgo.resolve_claude_bin(str(binary)) == str(binary)

    def test_override_expands_tilde(self, cgo, home):
        binary = home / "claude"
        binary.write_text("#!/bin/sh\n")
        binary.chmod(0o755)
        assert cgo.resolve_claude_bin("~/claude") == str(binary)


class TestDetectGithubUser:
    def test_prefers_git_config(self, cgo, monkeypatch):
        fake = FakeRun({"git": completed(stdout="octocat\n")})
        monkeypatch.setattr(cgo.subprocess, "run", fake)
        assert cgo.detect_github_user() == "octocat"
        assert [cmd for cmd, _ in fake.calls] == [["git", "config", "--get", "github.user"]]

    def test_falls_back_to_gh(self, cgo, monkeypatch):
        fake = FakeRun({"git": completed(returncode=1), "gh": completed(stdout="hubber\n")})
        monkeypatch.setattr(cgo.subprocess, "run", fake)
        assert cgo.detect_github_user() == "hubber"
        gh_cmd, gh_kwargs = fake.calls[1]
        assert gh_cmd == ["gh", "api", "user", "--jq", ".login"]
        assert gh_kwargs["timeout"] > 0

    def test_tolerates_missing_tools_and_timeouts(self, cgo, monkeypatch):
        fake = FakeRun({"git": FileNotFoundError("git"), "gh": subprocess.TimeoutExpired("gh", 10)})
        monkeypatch.setattr(cgo.subprocess, "run", fake)
        assert cgo.detect_github_user() == ""
        assert len(fake.calls) == 2

    def test_ignores_output_that_is_not_a_login(self, cgo, monkeypatch):
        fake = FakeRun({"git": completed(stdout="--oops"), "gh": completed(stdout="a b")})
        monkeypatch.setattr(cgo.subprocess, "run", fake)
        assert cgo.detect_github_user() == ""


# ── Project discovery ───────────────────────────────────────────────────────


class TestDiscovery:
    def test_finds_all_three_kinds_of_project(self, cgo, home):
        with_md = make_project(home, "code/with-md")
        with_dir = make_project(home, "code/with-dir", ".claude/")
        with_session = home / "work" / "with-session"
        with_session.mkdir(parents=True)
        add_session(cgo, home, with_session)
        (home / "code" / "plain").mkdir()

        assert cgo.find_projects(home) == sorted([with_md, with_dir, with_session])

    def test_session_folder_without_transcripts_does_not_count(self, cgo, home):
        project = home / "empty-session"
        project.mkdir()
        add_session(cgo, home, project, transcripts=0)
        assert cgo.find_projects(home) == []

    def test_global_claude_directory_is_not_a_project(self, cgo, home):
        # ~/.claude exists and even contains a CLAUDE.md, but ~ is not listed
        # for it and nothing inside ~/.claude is scanned.
        make_project(home, ".claude")
        make_project(home, ".claude/plugins/some-plugin")
        assert cgo.find_projects(home) == []

    def test_home_itself_can_be_a_project(self, cgo, home):
        (home / "CLAUDE.md").write_text("")
        assert cgo.find_projects(home) == [home]

    def test_similarly_named_sibling_of_claude_home_is_scanned(self, cgo, home):
        (home / ".claude").mkdir()
        project = make_project(home, ".claude-experiments/demo")
        assert cgo.find_projects(home) == [project]

    @pytest.mark.parametrize("noise", sorted(["node_modules", ".git", "Library", "Pods"]))
    def test_pruned_directories_are_skipped(self, cgo, home, noise):
        make_project(home, f"app/{noise}/dependency")
        make_project(home, f"app/{noise}")
        app = make_project(home, "app")
        assert cgo.find_projects(home) == [app]

    def test_directories_nested_in_a_gsd_project_are_skipped(self, cgo, home):
        project = make_project(home, "gsd-project")
        (project / ".planning").mkdir()
        make_project(home, "gsd-project/.planning/worktrees/feature")
        make_project(home, "gsd-project/packages/sub")
        assert cgo.find_projects(home) == [project]

    def test_planning_directory_in_the_search_root_does_not_hide_everything(self, cgo, home):
        (home / ".planning").mkdir()
        project = make_project(home, "code/app")
        assert cgo.find_projects(home) == [project]

    def test_depth_limit(self, cgo, home):
        at_limit = make_project(home, "/".join("abcdefgh"[: cgo.MAX_DEPTH]))
        make_project(at_limit, "too-deep")
        assert cgo.find_projects(home) == [at_limit]

    def test_search_root_other_than_home(self, cgo, home, tmp_path):
        root = (tmp_path / "elsewhere").resolve()
        inside = make_project(root, "inside")
        with_session = root / "with-session"
        with_session.mkdir()
        add_session(cgo, home, with_session)
        make_project(home, "outside")
        assert cgo.find_projects(root) == sorted([inside, with_session])

    def test_symlinked_directories_are_not_followed(self, cgo, home, tmp_path):
        target = make_project(tmp_path, "outside-target")
        (home / "link").symlink_to(target, target_is_directory=True)
        assert cgo.find_projects(home) == []

    def test_encode_project_path(self, cgo):
        assert cgo.encode_project_path(Path("/home/me/my_app.v2")) == "-home-me-my-app-v2"

    def test_has_conversations(self, cgo, home):
        project = home / "app"
        project.mkdir()
        assert cgo.has_conversations(project) is False
        session_dir = add_session(cgo, home, project, transcripts=0)
        assert cgo.has_conversations(project) is False
        (session_dir / "abc.jsonl").write_text("{}\n")
        assert cgo.has_conversations(project) is True

    def test_display_path(self, cgo, home, tmp_path):
        assert cgo.display_path(home) == "~"
        assert cgo.display_path(home / "code" / "app") == "~/code/app"
        assert cgo.display_path(tmp_path / "other") == str(tmp_path / "other")


class TestCache:
    def test_round_trip(self, cgo, home):
        projects = [make_project(home, "a"), make_project(home, "b")]
        cgo.save_cache(home, projects)
        assert home in cgo.cache_file().parents
        assert cgo.load_cache(home) == projects

    def test_missing_cache(self, cgo, home):
        assert cgo.load_cache(home) is None

    def test_stale_cache_is_ignored(self, cgo, home):
        cgo.save_cache(home, [make_project(home, "a")])
        old = time.time() - cgo.CACHE_MAX_AGE - 60
        os.utime(cgo.cache_file(), (old, old))
        assert cgo.load_cache(home) is None

    def test_cache_for_another_search_root_is_ignored(self, cgo, home, tmp_path):
        cgo.save_cache(home, [make_project(home, "a")])
        assert cgo.load_cache(tmp_path) is None

    def test_deleted_projects_are_dropped(self, cgo, home):
        kept = make_project(home, "kept")
        cgo.save_cache(home, [kept, home / "deleted"])
        assert cgo.load_cache(home) == [kept]

    def test_corrupt_cache_is_ignored(self, cgo, home):
        cgo.cache_file().parent.mkdir(parents=True)
        cgo.cache_file().write_bytes(b"\xff\xfe not utf-8")
        assert cgo.load_cache(home) is None

    def test_unwritable_cache_is_not_fatal(self, cgo, home):
        (home / ".cache").write_text("a file where the directory should be")
        cgo.save_cache(home, [])
        assert cgo.load_cache(home) is None

    def test_load_projects_uses_cache_until_rescan(self, cgo, home):
        first = make_project(home, "first")
        assert cgo.load_projects(home) == [first]
        second = make_project(home, "second")
        assert cgo.load_projects(home) == [first]
        assert cgo.load_projects(home, force_rescan=True) == [first, second]

    def test_clear_cache(self, cgo, home):
        cgo.save_cache(home, [])
        cgo.clear_cache()
        assert not cgo.cache_file().exists()
        cgo.clear_cache()  # already gone: no error


# ── Launch command ──────────────────────────────────────────────────────────


class TestClaudeCommand:
    def test_fresh_session_has_no_extra_arguments(self, cgo):
        assert cgo.build_claude_command("/bin/claude", False, False) == ["/bin/claude"]

    def test_resume_adds_continue(self, cgo):
        command = cgo.build_claude_command("/bin/claude", resume=True, skip_permissions=False)
        assert command == ["/bin/claude", "--continue"]

    def test_permission_bypass_only_when_enabled(self, cgo):
        flag = "--dangerously-skip-permissions"
        assert flag not in cgo.build_claude_command("claude", True, False)
        assert cgo.build_claude_command("claude", False, True) == ["claude", flag]
        assert cgo.build_claude_command("claude", True, True) == ["claude", "--continue", flag]

    def test_exec_claude_changes_directory_and_execs(self, cgo, home, monkeypatch, capsys):
        project = home / "app"
        project.mkdir()
        executed = []
        monkeypatch.setattr(cgo.os, "execv", lambda path, argv: executed.append((path, argv)))
        monkeypatch.chdir(home)

        cgo.exec_claude("/bin/claude", cgo.Launch(project, resume=True), skip_permissions=False)

        assert executed == [("/bin/claude", ["/bin/claude", "--continue"])]
        assert Path.cwd() == project
        assert "~/app" in capsys.readouterr().out

    def test_exec_claude_reports_failure(self, cgo, home, monkeypatch, capsys):
        monkeypatch.chdir(home)
        launch = cgo.Launch(home / "vanished", resume=False)
        assert cgo.exec_claude("/bin/claude", launch, skip_permissions=False) == 1
        assert "cannot launch claude" in capsys.readouterr().err


# ── Clone ───────────────────────────────────────────────────────────────────


class TestResolveClone:
    @pytest.fixture
    def clone_dir(self, home):
        return home / "code"

    def test_short_name_uses_github_user(self, cgo, clone_dir):
        assert cgo.resolve_clone("widget", clone_dir, "octocat") == (
            "git@github.com:octocat/widget.git",
            clone_dir / "widget",
        )

    def test_short_name_without_user_is_a_clear_error(self, cgo, clone_dir):
        with pytest.raises(cgo.CloneError, match=r"user/widget.*CGO_GITHUB_USER"):
            cgo.resolve_clone("widget", clone_dir)

    def test_owner_and_repo(self, cgo, clone_dir):
        assert cgo.resolve_clone(" other/widget ", clone_dir, "octocat") == (
            "git@github.com:other/widget.git",
            clone_dir / "widget",
        )

    def test_git_suffix_is_not_doubled(self, cgo, clone_dir):
        url, destination = cgo.resolve_clone("other/widget.git", clone_dir)
        assert url == "git@github.com:other/widget.git"
        assert destination == clone_dir / "widget"

    @pytest.mark.parametrize(
        "url",
        [
            "https://github.com/other/widget.git",
            "https://github.com/other/widget",
            "https://github.com/other/widget/",
            "git@github.com:other/widget.git",
            "ssh://git@example.com:2222/other/widget.git",
        ],
    )
    def test_urls_are_passed_through(self, cgo, clone_dir, url):
        assert cgo.resolve_clone(url, clone_dir) == (url, clone_dir / "widget")

    def test_existing_destination_is_an_error(self, cgo, clone_dir):
        (clone_dir / "widget").mkdir(parents=True)
        with pytest.raises(cgo.CloneError, match=r"~/code/widget already exists"):
            cgo.resolve_clone("other/widget", clone_dir)

    @pytest.mark.parametrize(
        "hostile",
        [
            "",
            "   ",
            "-u",
            "--upload-pack=touch /tmp/pwned",
            "--config=core.sshCommand=evil",
            "owner/-repo",
            "-owner/repo",
            "repo name",
            "owner/repo; rm -rf ~",
            "$(whoami)",
            "`id`",
            "..",
            ".",
            "owner/..",
            "../../etc",
            "a/b/c",
            "/absolute/path",
            "~/somewhere",
            "ext::sh -c 'touch /tmp/pwned'",
            "ext::sh",
            "file:///etc",
            "http://github.com/other/widget.git",
            "https://github.com/other/widget.git --upload-pack=evil",
            "https://github.com/other/--upload-pack=evil",
            "https://-oProxyCommand=evil/x",
            "git@-oProxyCommand=evil:other/widget.git",
            "https://github.com/other/..",
            "https://github.com/other/.git",
            "owner/repo\nsecond-line",
            "repo\x00",
        ],
    )
    def test_hostile_or_malformed_input_is_rejected(self, cgo, clone_dir, hostile):
        with pytest.raises(cgo.CloneError):
            cgo.resolve_clone(hostile, clone_dir, "octocat")

    def test_destination_never_escapes_clone_dir(self, cgo, clone_dir):
        for text in ("widget", "other/widget", "https://example.com/a/b/widget.git"):
            _, destination = cgo.resolve_clone(text, clone_dir, "octocat")
            assert destination.parent == clone_dir

    def test_is_short_repo_name(self, cgo):
        assert cgo.is_short_repo_name("widget")
        assert not cgo.is_short_repo_name("other/widget")
        assert not cgo.is_short_repo_name("git@github.com:other/widget.git")


class TestRunClone:
    def test_command_separates_options_from_arguments(self, cgo):
        command = cgo.build_clone_command("https://example.com/r.git", Path("/dest/r"))
        assert command == ["git", "clone", "--", "https://example.com/r.git", "/dest/r"]

    def test_success(self, cgo, monkeypatch):
        fake = FakeRun({"git": completed()})
        monkeypatch.setattr(cgo.subprocess, "run", fake)
        assert cgo.run_clone("https://example.com/r.git", Path("/dest/r")) == ""
        cmd, kwargs = fake.calls[0]
        assert cmd == ["git", "clone", "--", "https://example.com/r.git", "/dest/r"]
        assert kwargs["env"]["GIT_TERMINAL_PROMPT"] == "0"
        assert kwargs["timeout"] == cgo.CLONE_TIMEOUT
        assert kwargs.get("shell", False) is False

    def test_failure_reports_last_line_of_stderr(self, cgo, monkeypatch):
        stderr = "Cloning into 'r'...\nfatal: repository not found\n\n"
        monkeypatch.setattr(cgo.subprocess, "run", FakeRun({"git": completed(128, stderr=stderr)}))
        assert cgo.run_clone("u", Path("/d")) == "fatal: repository not found"

    def test_failure_with_no_output_does_not_crash(self, cgo, monkeypatch):
        monkeypatch.setattr(cgo.subprocess, "run", FakeRun({"git": completed(128)}))
        assert cgo.run_clone("u", Path("/d")) == "git clone failed (exit status 128)"

    def test_timeout(self, cgo, monkeypatch):
        fake = FakeRun({"git": subprocess.TimeoutExpired("git", cgo.CLONE_TIMEOUT)})
        monkeypatch.setattr(cgo.subprocess, "run", fake)
        assert "timed out" in cgo.run_clone("u", Path("/d"))

    def test_git_not_installed(self, cgo, monkeypatch):
        fake = FakeRun({"git": FileNotFoundError(2, "No such file or directory")})
        monkeypatch.setattr(cgo.subprocess, "run", fake)
        assert cgo.run_clone("u", Path("/d")).startswith("could not run git")

    @pytest.mark.parametrize(
        ("text", "expected"),
        [("", ""), ("\n\n", ""), ("one", "one"), ("one\ntwo\n", "two"), ("one\n  \n", "one")],
    )
    def test_last_line(self, cgo, text, expected):
        assert cgo.last_line(text) == expected


# ── Entry point ─────────────────────────────────────────────────────────────


class TestMain:
    def test_list_prints_projects_without_needing_claude(self, cgo, home, monkeypatch, capsys):
        project = make_project(home, "code/app")
        monkeypatch.setattr(cgo.shutil, "which", lambda name: None)
        assert cgo.main(["--list"]) == 0
        assert capsys.readouterr().out.splitlines() == [str(project)]

    def test_missing_claude_exits_with_an_error(self, cgo, monkeypatch, capsys):
        monkeypatch.setattr(cgo.shutil, "which", lambda name: None)
        assert cgo.main([]) == 2
        assert "not found on PATH" in capsys.readouterr().err

    def test_bad_configuration_exits_with_an_error(self, cgo, home, capsys):
        assert cgo.main(["--search-root", str(home / "nope"), "--list"]) == 2
        assert "not a directory" in capsys.readouterr().err

    def test_refuses_to_start_the_ui_without_a_terminal(self, cgo, monkeypatch, capsys):
        monkeypatch.setattr(cgo.shutil, "which", lambda name: "/bin/claude")
        monkeypatch.setattr(cgo.sys.stdin, "isatty", lambda: False, raising=False)
        assert cgo.main([]) == 2
        assert "interactive terminal" in capsys.readouterr().err
