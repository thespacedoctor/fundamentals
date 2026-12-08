"""*tests for the opt-in click entry point in `fundamentals.click_tools`*"""

import io
import logging
import os
import subprocess
import sys
import textwrap
from unittest import mock

import click
import pytest
from click.testing import CliRunner

from fundamentals import click_tools as click_tools_module


def _demo_group():
    """*build a small click program that uses the shared options, like a host package would*"""
    from fundamentals.click_tools import (
        click_tools,
        completion_command,
        shared_options,
        version_option,
    )

    calls = {}

    @click.group()
    @version_option(distributionName="fundamentals")
    def demo():
        """demo program"""

    @demo.command()
    @shared_options
    @click.argument("workspace", metavar="<workspaceDirectory>", required=False)
    @click.option("--no-stack", is_flag=True)
    @click.pass_context
    def run(ctx, **kwargs):
        """run something"""
        calls["tools"] = click_tools(ctx=ctx, projectName="demo", quitIfRunning=False)

    demo.add_command(completion_command())
    return demo, calls


# ARGUMENTS FROM THE CLICK CONTEXT


def test_arguments_from_context_gives_docopt_style_keys_for_the_whole_command_tree():
    # ARRANGE
    from fundamentals.click_tools import arguments_from_context

    seen = {}

    @click.group()
    @click.option("-q", "--quitOnFail", is_flag=True)
    def prog(**kwargs):
        pass

    @prog.group()
    def reduce(**kwargs):
        pass

    @reduce.command("sof")
    @click.argument("sofFile", metavar="<sofFile>")
    @click.option("-s", "--settings", "settings", metavar="<pathToSettingsFile>")
    @click.pass_context
    def reduce_sof(ctx, **kwargs):
        seen.update(arguments_from_context(ctx))

    @prog.command()
    @click.argument("files", metavar="<file>", nargs=-1)
    def check(**kwargs):
        pass

    # ACT
    result = CliRunner().invoke(prog, ["-q", "reduce", "sof", "my.sof", "-s", "x.yaml"])

    # ASSERT
    assert result.exit_code == 0, result.output
    assert seen == {
        "--quitOnFail": True,
        "reduce": True,
        "sof": True,
        "<sofFile>": "my.sof",
        "--settings": "x.yaml",
        "check": False,
        "<file>": [],
    }


def test_arguments_from_context_lets_a_flag_set_on_a_parent_command_stand():
    # ARRANGE
    from fundamentals.click_tools import arguments_from_context

    seen = {}

    @click.group()
    @click.option("-V", "--verbose", is_flag=True)
    def prog(**kwargs):
        pass

    @prog.command()
    @click.option("-V", "--verbose", is_flag=True)
    @click.pass_context
    def run(ctx, **kwargs):
        seen.update(arguments_from_context(ctx))

    # ACT
    CliRunner().invoke(prog, ["-V", "run"])

    # ASSERT
    assert seen["--verbose"] is True


# SETTINGS FILE SEARCH ORDER


def _invoke_demo(tmpPath, argv, home=None):
    demo, calls = _demo_group()
    home = home or (tmpPath / "home")
    home.mkdir(exist_ok=True)
    workDir = tmpPath / "work"
    workDir.mkdir(exist_ok=True)
    with mock.patch.dict(os.environ, {"HOME": str(home)}):
        previous = os.getcwd()
        os.chdir(workDir)
        try:
            result = CliRunner().invoke(demo, argv, catch_exceptions=False)
        finally:
            os.chdir(previous)
    return result, calls, home, workDir


def test_settings_given_with_the_settings_option_are_read(tmp_path):
    # ARRANGE
    settingsFile = tmp_path / "given.yaml"
    settingsFile.write_text("marker: given\n")

    # ACT
    result, calls, _, _ = _invoke_demo(tmp_path, ["run", "-s", str(settingsFile)])

    # ASSERT
    assert result.exit_code == 0, result.output
    arguments, settings, _, _ = calls["tools"].setup()
    assert settings["marker"] == "given"
    assert arguments["--settings"] == str(settingsFile)


def test_settings_in_the_working_folder_come_before_the_config_folder(tmp_path):
    # ARRANGE
    home = tmp_path / "home"
    (home / ".config" / "demo").mkdir(parents=True)
    (home / ".config" / "demo" / "demo.yaml").write_text("marker: config\n")
    (tmp_path / "work").mkdir()
    (tmp_path / "work" / "demo.yaml").write_text("marker: cwd\n")

    # ACT
    result, calls, _, _ = _invoke_demo(tmp_path, ["run"], home=home)

    # ASSERT
    assert result.exit_code == 0, result.output
    assert calls["tools"].setup()[1]["marker"] == "cwd"


def test_settings_in_the_config_folder_are_read_when_the_working_folder_has_none(
    tmp_path,
):
    # ARRANGE
    home = tmp_path / "home"
    (home / ".config" / "demo").mkdir(parents=True)
    (home / ".config" / "demo" / "demo.yaml").write_text("marker: config\n")

    # ACT
    result, calls, _, _ = _invoke_demo(tmp_path, ["run"], home=home)

    # ASSERT
    assert result.exit_code == 0, result.output
    assert calls["tools"].setup()[1]["marker"] == "config"


def test_first_use_copies_the_default_settings_file_into_the_config_folder(tmp_path):
    # ARRANGE
    from fundamentals.click_tools import click_tools

    hostDir = tmp_path / "hostpackage"
    hostDir.mkdir()
    (hostDir / "default_settings.yaml").write_text("marker: default\n")
    home = tmp_path / "home"
    (home / ".config" / "demo").mkdir(parents=True)
    workDir = tmp_path / "work"
    workDir.mkdir()

    # ACT
    with mock.patch.dict(os.environ, {"HOME": str(home)}):
        previous = os.getcwd()
        os.chdir(workDir)
        try:
            su = click_tools(
                arguments={"--settings": None},
                projectName="demo",
                hostFile=str(hostDir / "cli.py"),
                quitIfRunning=False,
            )
        finally:
            os.chdir(previous)

    # ASSERT
    copied = home / ".config" / "demo" / "demo.yaml"
    assert copied.read_text() == "marker: default\n"
    assert su.setup()[1]["marker"] == "default"


def test_init_creates_the_settings_file_in_the_workspace_directory(tmp_path):
    # ARRANGE
    from fundamentals.click_tools import click_tools

    hostDir = tmp_path / "hostpackage"
    hostDir.mkdir()
    (hostDir / "default_settings.yaml").write_text("marker: default\n")
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    # ACT
    with mock.patch.dict(os.environ, {"HOME": str(tmp_path / "home")}):
        click_tools(
            arguments={
                "--settings": None,
                "init": True,
                "<workspaceDirectory>": str(workspace),
            },
            projectName="demo",
            hostFile=str(hostDir / "cli.py"),
            quitIfRunning=False,
            createLogger=False,
        )

    # ASSERT
    assert (workspace / "demo.yaml").read_text() == "marker: default\n"


def test_host_file_defaults_to_the_module_of_the_click_command():
    # ARRANGE
    from fundamentals.click_tools import click_tools

    seen = {}

    @click.command()
    @click.option("-s", "--settings", "settings")
    @click.pass_context
    def run(ctx, settings):
        with mock.patch("fundamentals.tools.tools.__init__", return_value=None):
            seen["tools"] = click_tools(ctx=ctx, projectName="demo")

    # ACT
    CliRunner().invoke(run, [], catch_exceptions=False)

    # ASSERT
    assert seen["tools"]._callerFile == __file__


def test_host_file_defaults_to_the_calling_module_without_a_context():
    # ARRANGE
    from fundamentals.click_tools import click_tools

    # ACT
    with mock.patch("fundamentals.tools.tools.__init__", return_value=None):
        su = click_tools(arguments={}, projectName="demo")

    # ASSERT
    assert su._callerFile == __file__


# LOGGER AND VERBOSE


def test_verbose_sets_the_verbose_log_level_on_the_console_logger(tmp_path):
    # ARRANGE
    from fundamentals.click_tools import click_tools

    settingsFile = tmp_path / "plain.yaml"
    settingsFile.write_text("marker: plain\n")

    # ACT
    su = click_tools(
        arguments={"--settings": str(settingsFile), "--verbose": True},
        projectName="demo",
        logLevel="WARNING",
        verboseLogLevel="DEBUG",
        quitIfRunning=False,
    )

    # ASSERT
    assert isinstance(su.setup()[2], logging.Logger)
    assert logging.getLogger().level == logging.DEBUG


def test_verbose_leaves_the_log_level_alone_without_a_verbose_log_level(tmp_path):
    # ARRANGE
    from fundamentals.click_tools import click_tools

    settingsFile = tmp_path / "plain.yaml"
    settingsFile.write_text("marker: plain\n")

    # ACT
    click_tools(
        arguments={"--settings": str(settingsFile), "--verbose": True},
        projectName="demo",
        logLevel="WARNING",
        quitIfRunning=False,
    )

    # ASSERT
    assert logging.getLogger().level == logging.WARNING


def test_shared_options_add_settings_and_verbose(tmp_path):
    # ARRANGE
    from fundamentals.click_tools import shared_options

    seen = {}

    @click.command()
    @shared_options
    def run(settings, verbose):
        seen.update(settings=settings, verbose=verbose)

    # ACT
    result = CliRunner().invoke(run, ["-V", "--settings", "x.yaml"])

    # ASSERT
    assert result.exit_code == 0, result.output
    assert seen == {"settings": "x.yaml", "verbose": True}


# VERSION


def test_version_option_prints_the_distribution_version_with_a_v_prefix():
    # ARRANGE
    from importlib.metadata import version

    demo, _ = _demo_group()

    # ACT
    result = CliRunner().invoke(demo, ["--version"])

    # ASSERT
    assert result.exit_code == 0
    assert result.output == f"v{version('fundamentals')}\n"


def test_version_option_prints_a_question_mark_for_an_unknown_distribution():
    # ARRANGE
    from fundamentals.click_tools import version_option

    @click.command()
    @version_option(distributionName="no-such-distribution-xyz")
    def prog():
        pass

    # ACT
    result = CliRunner().invoke(prog, ["--version"])

    # ASSERT
    assert result.output == "v?\n"


# QUIT IF RUNNING


def test_quit_if_running_exits_when_the_same_command_is_already_running(
    tmp_path, capsys
):
    # ARRANGE
    from fundamentals.click_tools import click_tools

    settingsFile = tmp_path / "plain.yaml"
    settingsFile.write_text("marker: plain\n")
    otherProcess = mock.Mock(pid=-1)
    otherProcess.cmdline.return_value = ["python"] + sys.argv

    # ACT
    with (
        mock.patch(
            "fundamentals.tools.psutil.process_iter", return_value=[otherProcess]
        ),
        pytest.raises(SystemExit) as exitInfo,
    ):
        click_tools(arguments={"--settings": str(settingsFile)}, projectName="demo")

    # ASSERT
    assert exitInfo.value.code == 0
    assert "already running" in capsys.readouterr().out


# OSC 8 DOCS LINKS


class _FakeStream(io.StringIO):
    def __init__(self, isTty):
        super().__init__()
        self._isTty = isTty

    def isatty(self):
        return self._isTty


def test_docs_link_writes_an_osc8_hyperlink_on_a_terminal():
    # ARRANGE
    from fundamentals.click_tools import docs_link

    # ACT
    with mock.patch.dict(os.environ, {"TERM": "xterm-256color"}):
        os.environ.pop("NO_COLOR", None)
        link = docs_link(
            "https://example.org/page", text="the page", stream=_FakeStream(True)
        )

    # ASSERT
    assert link == "\x1b]8;;https://example.org/page\x1b\\the page\x1b]8;;\x1b\\"


def test_docs_link_uses_the_url_as_text_by_default():
    # ARRANGE
    from fundamentals.click_tools import docs_link

    # ACT
    with mock.patch.dict(os.environ, {"TERM": "xterm-256color"}):
        os.environ.pop("NO_COLOR", None)
        link = docs_link("https://example.org/page", stream=_FakeStream(True))

    # ASSERT
    assert (
        link
        == "\x1b]8;;https://example.org/page\x1b\\https://example.org/page\x1b]8;;\x1b\\"
    )


@pytest.mark.parametrize(
    ("isTty", "environment"),
    [
        (False, {"TERM": "xterm-256color"}),
        (True, {"TERM": "xterm-256color", "NO_COLOR": "1"}),
        (True, {"TERM": "dumb"}),
    ],
)
def test_docs_link_writes_the_plain_url_when_hyperlinks_are_not_supported(
    isTty, environment
):
    # ARRANGE
    from fundamentals.click_tools import docs_link

    # ACT
    with mock.patch.dict(os.environ, environment):
        if "NO_COLOR" not in environment:
            os.environ.pop("NO_COLOR", None)
        link = docs_link(
            "https://example.org/page", text="the page", stream=_FakeStream(isTty)
        )

    # ASSERT
    assert link == "https://example.org/page"


# SHELL COMPLETION


@pytest.mark.parametrize(
    ("shell", "marker"),
    [
        ("bash", "complete -o nosort -F _demo_completion demo"),
        ("zsh", "#compdef demo"),
        ("fish", "complete --no-files --command demo"),
    ],
)
def test_completion_command_prints_the_script_for_each_shell(shell, marker):
    # ARRANGE
    demo, _ = _demo_group()

    # ACT
    result = CliRunner().invoke(demo, ["completion", shell], prog_name="demo")

    # ASSERT
    assert result.exit_code == 0, result.output
    assert marker in result.output
    assert "_DEMO_COMPLETE" in result.output


def test_completion_command_refuses_an_unknown_shell():
    # ARRANGE
    demo, _ = _demo_group()

    # ACT
    result = CliRunner().invoke(demo, ["completion", "tcsh"], prog_name="demo")

    # ASSERT
    assert result.exit_code != 0


# RICH-CLICK COLOUR


def _rich_program_source():
    return textwrap.dedent(
        """
        import rich_click as click
        from fundamentals.click_tools import configure_rich_click

        configure_rich_click()

        @click.group()
        def demo():
            '''demo program'''

        @demo.command()
        @click.option("--flag", is_flag=True, help="a flag")
        def run(flag):
            '''run something'''

        demo(prog_name="demo")
        """
    )


@pytest.mark.parametrize(
    "environment", [{}, {"NO_COLOR": "1"}, {"FORCE_COLOR": "1", "NO_COLOR": "1"}]
)
def test_piped_rich_click_help_has_no_escape_codes(tmp_path, environment):
    # ARRANGE
    script = tmp_path / "demo.py"
    script.write_text(_rich_program_source())
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in ("NO_COLOR", "FORCE_COLOR")
    }
    env.update(environment)
    env["PYTHONPATH"] = os.pathsep.join(sys.path)

    # ACT
    completed = subprocess.run(
        [sys.executable, str(script), "--help"],
        capture_output=True,
        text=True,
        env=env,
        check=False,
        cwd=tmp_path,
    )

    # ASSERT
    assert completed.returncode == 0, completed.stderr
    assert "demo program" in completed.stdout
    assert "\x1b[" not in completed.stdout


def test_colour_is_turned_off_when_no_color_is_set():
    # ARRANGE
    import rich_click

    from fundamentals.click_tools import configure_rich_click

    # ACT
    with (
        mock.patch.dict(os.environ, {"NO_COLOR": "1"}),
        mock.patch.object(rich_click.rich_click, "COLOR_SYSTEM", "auto"),
        mock.patch.object(rich_click.rich_click, "FORCE_TERMINAL", None),
    ):
        configure_rich_click(stream=_FakeStream(True))
        colourSystem = rich_click.rich_click.COLOR_SYSTEM

    # ASSERT
    assert colourSystem is None


def test_colour_is_turned_off_when_the_output_is_not_a_terminal():
    # ARRANGE
    import rich_click

    from fundamentals.click_tools import configure_rich_click

    # ACT
    with mock.patch.dict(os.environ, {}):
        os.environ.pop("NO_COLOR", None)
        with (
            mock.patch.object(rich_click.rich_click, "COLOR_SYSTEM", "auto"),
            mock.patch.object(rich_click.rich_click, "FORCE_TERMINAL", None),
        ):
            configure_rich_click(stream=_FakeStream(False))
            colourSystem = rich_click.rich_click.COLOR_SYSTEM

    # ASSERT
    assert colourSystem is None


def test_colour_is_left_on_for_a_terminal():
    # ARRANGE
    import rich_click

    from fundamentals.click_tools import configure_rich_click

    # ACT
    with mock.patch.dict(os.environ, {}):
        os.environ.pop("NO_COLOR", None)
        with (
            mock.patch.object(rich_click.rich_click, "COLOR_SYSTEM", "auto"),
            mock.patch.object(rich_click.rich_click, "FORCE_TERMINAL", None),
        ):
            configure_rich_click(stream=_FakeStream(True))
            colourSystem = rich_click.rich_click.COLOR_SYSTEM

    # ASSERT
    assert colourSystem == "auto"


# SHARED COLOURS FOR THE SETTINGS MESSAGE AND THE PROGRESS BAR


def test_header_and_progress_colours_match_the_rich_click_theme():
    # ARRANGE
    from fundamentals import click_tools

    # ACT
    colours = (click_tools.HEADER_COLOUR, click_tools.PROGRESS_COLOUR)

    # ASSERT
    assert colours == ("yellow", "cyan")


def test_rich_click_is_the_version_the_colour_constants_were_checked_against():
    # ARRANGE
    from importlib.metadata import version

    # ACT
    installed = version("rich-click")

    # ASSERT
    assert installed == "1.9.9", (
        "rich-click changed: recheck HEADER_COLOUR and PROGRESS_COLOUR in "
        "fundamentals/click_tools.py against the usage heading and option colours in its default theme"
    )


def test_terminal_colour_keeps_the_colour_on_a_terminal():
    # ARRANGE
    from fundamentals.click_tools import terminal_colour

    # ACT
    with mock.patch.dict(os.environ):
        os.environ.pop("NO_COLOR", None)
        colour = terminal_colour("cyan", stream=_FakeStream(True))

    # ASSERT
    assert colour == "cyan"


def test_terminal_colour_is_none_when_the_output_is_not_a_terminal():
    # ARRANGE
    from fundamentals.click_tools import terminal_colour

    # ACT
    with mock.patch.dict(os.environ):
        os.environ.pop("NO_COLOR", None)
        colour = terminal_colour("cyan", stream=_FakeStream(False))

    # ASSERT
    assert colour is None


def test_terminal_colour_is_none_when_no_color_is_set():
    # ARRANGE
    from fundamentals.click_tools import terminal_colour

    # ACT
    with mock.patch.dict(os.environ, {"NO_COLOR": "1"}):
        colour = terminal_colour("cyan", stream=_FakeStream(True))

    # ASSERT
    assert colour is None


def test_header_text_is_yellow_on_a_terminal():
    # ARRANGE
    from fundamentals.click_tools import header_text

    # ACT
    with mock.patch.dict(os.environ):
        os.environ.pop("NO_COLOR", None)
        text = header_text("Usage:", stream=_FakeStream(True))

    # ASSERT
    assert text == "\x1b[33mUsage:\x1b[0m"


@pytest.mark.parametrize(
    "isTty, environment", [(False, {}), (True, {"NO_COLOR": "1"})]
)
def test_header_text_is_plain_off_a_terminal_or_under_no_color(isTty, environment):
    # ARRANGE
    from fundamentals.click_tools import header_text

    # ACT
    with mock.patch.dict(os.environ, environment):
        if "NO_COLOR" not in environment:
            os.environ.pop("NO_COLOR", None)
        text = header_text("Usage:", stream=_FakeStream(isTty))

    # ASSERT
    assert text == "Usage:"


def test_display_path_is_relative_to_the_working_folder_when_the_file_is_below_it(
    tmp_path, monkeypatch
):
    # ARRANGE
    from fundamentals.click_tools import display_path

    (tmp_path / "work").mkdir()
    monkeypatch.chdir(tmp_path / "work")

    # ACT
    shown = display_path(str(tmp_path / "work" / "sub" / "proj.yaml"))

    # ASSERT
    assert shown == os.path.join("sub", "proj.yaml")


def test_display_path_starts_with_a_tilde_when_the_file_is_in_the_home_folder_only(
    tmp_path, monkeypatch
):
    # ARRANGE
    from fundamentals.click_tools import display_path

    home = tmp_path / "home"
    (tmp_path / "work").mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.chdir(tmp_path / "work")

    # ACT
    shown = display_path(str(home / ".config" / "proj" / "proj.yaml"))

    # ASSERT
    assert shown == os.path.join("~", ".config", "proj", "proj.yaml")


def test_display_path_is_absolute_when_the_file_is_outside_the_working_and_home_folders(
    tmp_path, monkeypatch
):
    # ARRANGE
    from fundamentals.click_tools import display_path

    (tmp_path / "work").mkdir()
    (tmp_path / "home").mkdir()
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.chdir(tmp_path / "work")
    elsewhere = str(tmp_path / "elsewhere" / "proj.yaml")

    # ACT
    shown = display_path(elsewhere)

    # ASSERT
    assert shown == elsewhere


def test_display_path_treats_a_path_on_another_drive_as_not_below_the_folder(
    tmp_path, monkeypatch
):
    # ARRANGE
    from fundamentals.click_tools import display_path

    monkeypatch.chdir(tmp_path)
    elsewhere = str(tmp_path / "elsewhere" / "proj.yaml")

    # ACT
    with mock.patch(
        "fundamentals.click_tools.os.path.commonpath", side_effect=ValueError
    ):
        shown = display_path(elsewhere)

    # ASSERT
    assert shown == elsewhere


# THE DOCOPT PATH IS UNCHANGED


DOCOPT_FIXTURE = '''
"""
Usage:
    fixtureprog run <thing> [-s <pathToSettingsFile>]

Options:
    -s, --settings <pathToSettingsFile>    the settings file
"""
import sys
from fundamentals import tools

su = tools(arguments=None, docString=__doc__, projectName="fixtureprog", quitIfRunning=False)
arguments, settings, log, dbConn = su.setup()
print(arguments["<thing>"], settings["marker"])
'''


def test_a_docopt_program_still_runs_through_tools(tmp_path):
    # ARRANGE
    script = tmp_path / "fixtureprog.py"
    script.write_text(DOCOPT_FIXTURE)
    settingsFile = tmp_path / "s.yaml"
    settingsFile.write_text("marker: docopt\n")
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(sys.path))

    # ACT
    completed = subprocess.run(
        [sys.executable, str(script), "run", "widget", "-s", str(settingsFile)],
        capture_output=True,
        text=True,
        env=env,
        check=False,
        cwd=tmp_path,
    )

    # ASSERT
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip() == "widget docopt"


def test_settings_option_and_verbose_option_can_be_used_alone():
    # ARRANGE
    from fundamentals.click_tools import settings_option, verbose_option

    seen = {}

    @click.group()
    def prog():
        pass

    @prog.command()
    @settings_option
    def listing(settings):
        seen["listing"] = settings

    @prog.command()
    @verbose_option
    def talk(verbose):
        seen["talk"] = verbose

    # ACT
    listingResult = CliRunner().invoke(prog, ["listing", "-s", "x.yaml"])
    talkResult = CliRunner().invoke(prog, ["talk", "-V"])
    refused = CliRunner().invoke(prog, ["listing", "-V"])

    # ASSERT
    assert listingResult.exit_code == 0 and talkResult.exit_code == 0
    assert seen == {"listing": "x.yaml", "talk": True}
    assert refused.exit_code != 0


def test_an_optional_argument_metavar_in_brackets_keeps_its_docopt_key():
    # ARRANGE
    from fundamentals.click_tools import arguments_from_context

    seen = {}

    @click.command()
    @click.argument("workspace", metavar="[<workspaceDirectory>]", required=False)
    @click.pass_context
    def run(ctx, workspace):
        seen.update(arguments_from_context(ctx))

    # ACT
    CliRunner().invoke(run, ["ws"])

    # ASSERT
    assert seen == {"<workspaceDirectory>": "ws"}


def test_completion_command_can_use_a_custom_command_class():
    # ARRANGE
    class custom_command(click.Command):
        pass

    # ACT
    command = click_tools_module.completion_command("mypackage", cls=custom_command)

    # ASSERT
    assert isinstance(command, custom_command)


def test_the_settings_option_completes_file_paths(tmp_path, monkeypatch):
    # ARRANGE
    from click.shell_completion import ShellComplete

    @click.command()
    @click_tools_module.settings_option
    def run(settings):
        pass

    monkeypatch.chdir(tmp_path)

    # ACT
    completions = ShellComplete(run, {}, "run", "_RUN_COMPLETE").get_completions(
        ["-s"], ""
    )

    # ASSERT
    assert [item.type for item in completions] == ["file"]


def test_the_settings_option_keeps_the_path_as_given():
    # ARRANGE
    @click.command()
    @click_tools_module.settings_option
    def run(settings):
        click.echo(repr(settings))

    # ACT
    result = CliRunner().invoke(run, ["-s", "some/dir/"])

    # ASSERT
    assert result.output.strip() == "'some/dir/'"
