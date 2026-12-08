"""
*An opt-in click entry point for a cl-util, beside the docopt-based `tools`*

A package that moves its command line from docopt to click uses these helpers. The settings and logger setup
is the same code that `tools` runs, so the two paths cannot drift.

Author
: David Young
"""

import inspect
import os
import sys
from collections.abc import Callable
from typing import IO

import click

from .tools import package_version, tools

# THE ESCAPE SEQUENCES THAT OPEN AND CLOSE AN OSC 8 TERMINAL HYPERLINK
OSC8_OPEN = "\x1b]8;;{url}\x1b\\"
OSC8_CLOSE = "\x1b]8;;\x1b\\"

COMPLETION_SHELLS = ("bash", "zsh", "fish")

# THE COLOURS OF RICH-CLICK 1.9.9'S DEFAULT THEME: THE `Usage:` HEADING AND THE OPTION NAMES.
# RICH-CLICK 1.9.9 HOLDS ITS STYLES AS `FromTheme` PLACEHOLDERS, SO THEY CANNOT BE READ AT RUN TIME.
# A TEST PINS THE RICH-CLICK VERSION: RECHECK THESE TWO WHEN IT CHANGES.
HEADER_COLOUR = "yellow"
PROGRESS_COLOUR = "cyan"


def arguments_from_context(ctx: click.Context) -> dict:
    """*Return a docopt-style arguments dictionary for the click command being run*

    The dictionary has one key for every command, option and argument in the whole program, as docopt gives for a
    usage block, so code written for docopt keeps working:

    - a command name maps to *True* when it is part of the command being run, and *False* otherwise;
    - an option maps to its first long name (``--settings``), or its first short name when it has no long one;
    - an argument maps to its ``metavar`` when that is written as ``<name>`` (or ``[<name>]``), and to ``<name>``
      otherwise.

    An option set on a parent command keeps its value when the subcommand leaves the same option unset, so a flag
    can be given before or after the subcommand name. Multiple values are returned as a list.

    **Key Arguments**

    - ``ctx`` -- the click context of the command being run

    **Return**

    - ``arguments`` -- the docopt-style arguments dictionary

    **Usage**

    ```python
    @cli.command()
    @click.argument("sofFile", metavar="<sofFile>")
    @click.pass_context
    def run(ctx, **kwargs):
        arguments = arguments_from_context(ctx)
        sofFile = arguments["<sofFile>"]
    ```
    """
    chain = []
    thisCtx = ctx
    while thisCtx is not None:
        chain.insert(0, thisCtx)
        thisCtx = thisCtx.parent

    arguments = {}
    _add_default_keys(chain[0].command, arguments, isRoot=True)

    for thisCtx in chain:
        if thisCtx.parent is not None:
            arguments[thisCtx.command.name] = True
        for param in thisCtx.command.params:
            value = thisCtx.params.get(param.name)
            if _is_unset(value):
                continue
            arguments[_docopt_key(param)] = (
                list(value) if isinstance(value, tuple) else value
            )

    return arguments


def _add_default_keys(
    command: click.Command, arguments: dict, isRoot: bool = False
) -> None:
    """*add the unset docopt-style key of every command, option and argument below ``command``*"""
    if not isRoot:
        arguments.setdefault(command.name, False)
    for param in command.params:
        if getattr(param, "expose_value", True) is False:
            continue
        arguments.setdefault(_docopt_key(param), _default_value(param))
    for subcommand in getattr(command, "commands", {}).values():
        _add_default_keys(subcommand, arguments)


def _docopt_key(param: click.Parameter) -> str:
    """*return the docopt-style key of a click option or argument*"""
    if isinstance(param, click.Argument):
        # AN OPTIONAL OR REPEATED ARGUMENT MAY SHOW AS `[<name>]` OR `<name>...` IN THE HELP
        metavar = (param.metavar or "").strip("[]").removesuffix("...")
        if metavar.startswith("<") and metavar.endswith(">"):
            return metavar
        return f"<{param.name}>"
    longNames = [opt for opt in param.opts if opt.startswith("--")]
    return longNames[0] if longNames else param.opts[0]


def _default_value(param: click.Parameter) -> object:
    """*return the value docopt gives a parameter that is not on the command line*"""
    if param.multiple or param.nargs == -1:
        return []
    if isinstance(param, click.Option) and param.is_flag:
        return False
    return None


def _is_unset(value: object) -> bool:
    """*return True when a click parameter value means the parameter was not given*"""
    return value is None or value is False or value == ()


def settings_option(function: Callable) -> Callable:
    """*Add the shared ``-s/--settings <pathToSettingsFile>`` option to a click command*

    The value reaches the command as the ``settings`` keyword argument, and appears in ``arguments_from_context``
    as ``--settings``.

    **Key Arguments**

    - ``function`` -- the click command function

    **Return**

    - ``function`` -- the function with the option added

    **Usage**

    ```python
    @cli.command()
    @settings_option
    def run(settings):
        ...
    ```
    """
    return click.option(
        "-s",
        "--settings",
        "settings",
        metavar="<pathToSettingsFile>",
        # A PATH TYPE GIVES FILE-NAME COMPLETION; THE VALUE STAYS THE STRING AS GIVEN AND IS NOT CHECKED
        type=click.Path(),
        help="the settings file",
    )(function)


def verbose_option(function: Callable) -> Callable:
    """*Add the shared ``-V/--verbose`` flag to a click command*

    The value reaches the command as the ``verbose`` keyword argument, and appears in ``arguments_from_context``
    as ``--verbose``.

    **Key Arguments**

    - ``function`` -- the click command function

    **Return**

    - ``function`` -- the function with the option added

    **Usage**

    ```python
    @cli.command()
    @verbose_option
    def run(verbose):
        ...
    ```
    """
    return click.option(
        "-V", "--verbose", "verbose", is_flag=True, help="more verbose output"
    )(function)


def shared_options(function: Callable) -> Callable:
    """*Add the shared ``-s/--settings`` and ``-V/--verbose`` options to a click command*

    The values reach the command as the ``settings`` and ``verbose`` keyword arguments, and appear in
    ``arguments_from_context`` as ``--settings`` and ``--verbose``.

    **Key Arguments**

    - ``function`` -- the click command function

    **Return**

    - ``function`` -- the function with both options added

    **Usage**

    ```python
    @cli.command()
    @shared_options
    def run(settings, verbose):
        ...
    ```
    """
    return settings_option(verbose_option(function))


def version_option(distributionName: str) -> Callable:
    """*Add a ``--version`` option that prints ``v<version>`` from the distribution's metadata*

    The version is read only when the option is used, and is ``?`` when the distribution is not installed.

    **Key Arguments**

    - ``distributionName`` -- the distribution name, as on PyPI

    **Usage**

    ```python
    @click.group()
    @version_option(distributionName="mypackage")
    def cli():
        ...
    ```
    """

    def print_version(ctx, param, value):
        if not value or ctx.resilient_parsing:
            return
        click.echo(f"v{package_version(distributionName)}")
        ctx.exit()

    return click.option(
        "-v",
        "--version",
        is_flag=True,
        expose_value=False,
        is_eager=True,
        callback=print_version,
        help="show version",
    )


class click_tools(tools):
    """
    *The settings, logger and database setup of `tools`, for a click command*

    It takes the arguments from the click context (or a docopt-style dictionary) instead of parsing a docopt usage
    block, then runs the `tools` setup: the same settings-file search order, ``~/.config/<projectName>`` default,
    default-settings copy, ``init`` handling, ``quitIfRunning`` check, logger and database connection.

    **Key Arguments**

    - ``ctx`` -- the click context of the command being run. Default *None*.
    - ``arguments`` -- a docopt-style arguments dictionary, used instead of ``ctx``. Default *None*.
    - ``projectName`` -- the project name, used for the ``~/.config/<projectName>/<projectName>.yaml`` default.
    - ``distributionName`` -- the distribution name if it differs from ``projectName``. Default *False*.
    - ``logLevel`` -- the console log level when no settings file configures logging. Default *WARNING*.
    - ``verboseLogLevel`` -- the console log level to use instead when ``--verbose`` is set. Default *None*, which
      keeps ``logLevel``.
    - ``orderedSettings`` -- read the settings into an ordered dictionary. Default *False*.
    - ``defaultSettingsFile`` -- the default settings file to copy on first use. Default *False*.
    - ``quitIfRunning`` -- exit if the same command is already running. Default *True*.
    - ``createLogger`` -- build a logger. Default *True*.
    - ``hostFile`` -- the file where the search for ``advanced_settings.yaml`` and the default settings file starts.
      Default: the module of the click command, or the calling module when no ``ctx`` is given.

    **Usage**

    ```python
    import rich_click as click
    from fundamentals.click_tools import click_tools, shared_options, version_option

    @click.group()
    @version_option(distributionName="mypackage")
    def cli():
        "mypackage does things"

    @cli.command()
    @shared_options
    @click.argument("workspace", metavar="<workspaceDirectory>", required=False)
    @click.pass_context
    def run(ctx, **kwargs):
        "run the thing"
        arguments, settings, log, dbConn = click_tools(ctx=ctx, projectName="mypackage").setup()
        log.info(arguments["<workspaceDirectory>"])

    if __name__ == "__main__":
        cli()
    ```
    """

    def __init__(
        self,
        ctx: click.Context | None = None,
        arguments: dict | None = None,
        projectName: str | bool = False,
        distributionName: str | bool = False,
        logLevel: str = "WARNING",
        verboseLogLevel: str | None = None,
        orderedSettings: bool = False,
        defaultSettingsFile: str | bool = False,
        quitIfRunning: bool = True,
        createLogger: bool = True,
        hostFile: str | None = None,
    ) -> None:
        if arguments is None:
            if ctx is None:
                raise TypeError(
                    "click_tools needs either a click context (ctx) or an arguments dictionary"
                )
            arguments = arguments_from_context(ctx)

        if hostFile is None:
            if ctx is not None and ctx.command.callback is not None:
                hostFile = inspect.getfile(inspect.unwrap(ctx.command.callback))
            else:
                hostFile = inspect.stack()[1][1]
        self._callerFile = os.path.abspath(hostFile)

        if verboseLogLevel and arguments.get("--verbose"):
            logLevel = verboseLogLevel

        super().__init__(
            arguments=arguments,
            docString=None,
            logLevel=logLevel,
            projectName=projectName,
            distributionName=distributionName,
            orderedSettings=orderedSettings,
            defaultSettingsFile=defaultSettingsFile,
            quitIfRunning=quitIfRunning,
            createLogger=createLogger,
        )


def _is_plain_output(stream: IO | None = None) -> bool:
    """*return True when output to ``stream`` must be plain text: it is not a terminal, or ``NO_COLOR`` is set*"""
    stream = stream if stream is not None else sys.stdout
    isTty = hasattr(stream, "isatty") and stream.isatty()
    return not isTty or bool(os.environ.get("NO_COLOR"))


def terminal_colour(colour: str, stream: IO | None = None) -> str | None:
    """*Return ``colour`` when ``stream`` is a terminal that shows colour, and *None* otherwise*

    The answer is *None* when the stream is not a terminal or when ``NO_COLOR`` is set, the same rule
    ``configure_rich_click`` follows.

    **Key Arguments**

    - ``colour`` -- the colour name
    - ``stream`` -- the output stream. Default *sys.stdout*.

    **Return**

    - ``colour`` -- the colour name, or *None* for no colour

    **Usage**

    ```python
    from fundamentals.click_tools import PROGRESS_COLOUR, terminal_colour

    barColour = terminal_colour(PROGRESS_COLOUR, stream=sys.stderr)
    ```
    """
    return None if _is_plain_output(stream) else colour


def header_text(text: str, stream: IO | None = None) -> str:
    """*Return ``text`` styled like the rich-click usage heading, or plain text when colour is off*

    **Key Arguments**

    - ``text`` -- the heading text
    - ``stream`` -- the stream the text is written to. Default *sys.stdout*.

    **Return**

    - ``text`` -- the text, in ``HEADER_COLOUR`` on a terminal and unchanged otherwise

    **Usage**

    ```python
    print(header_text("Default settings have been added"))
    ```
    """
    colour = terminal_colour(HEADER_COLOUR, stream)
    return click.style(text, fg=colour) if colour else text


def display_path(path: str) -> str:
    """*Return a short path to show a person: relative to the current folder, then ``~``, then absolute*

    A path below the current folder is shown relative to it. Otherwise a path below the home folder starts with
    ``~``. Any other path is shown as an absolute path.

    **Key Arguments**

    - ``path`` -- the path to show

    **Return**

    - ``shown`` -- the path to print

    **Usage**

    ```python
    print(display_path("/home/me/.config/proj/proj.yaml"))
    ```
    """
    for base, prefix in ((os.getcwd(), ""), (os.path.expanduser("~"), "~")):
        relative = _relative_to(path, base)
        if relative is not None:
            return os.path.join(prefix, relative)
    return os.path.abspath(path)


def _relative_to(path: str, base: str) -> str | None:
    """*return ``path`` relative to ``base``, or None when ``path`` is not below ``base``*

    The paths are compared as given first, then with symbolic links resolved, because a folder such as
    ``/tmp`` can be a link to another folder.
    """
    for thisPath, thisBase in (
        (os.path.abspath(path), os.path.abspath(base)),
        (os.path.realpath(path), os.path.realpath(base)),
    ):
        try:
            isBelow = os.path.commonpath([thisPath, thisBase]) == thisBase
        except ValueError:
            # PATHS ON DIFFERENT WINDOWS DRIVES HAVE NO COMMON PATH
            continue
        if isBelow:
            return os.path.relpath(thisPath, thisBase)
    return None


def supports_hyperlinks(stream: IO | None = None) -> bool:
    """*Return True when ``stream`` is a terminal that can show OSC 8 hyperlinks*

    The answer is *False* when the stream is not a terminal, when ``NO_COLOR`` is set, or when ``TERM`` is ``dumb``.

    **Key Arguments**

    - ``stream`` -- the output stream. Default *sys.stdout*.

    **Return**

    - ``supported`` -- True when a hyperlink can be written

    **Usage**

    ```python
    if supports_hyperlinks():
        ...
    ```
    """
    if _is_plain_output(stream):
        return False
    return os.environ.get("TERM", "") != "dumb"


def docs_link(url: str, text: str | None = None, stream: IO | None = None) -> str:
    """*Return a docs link: a clickable OSC 8 hyperlink on a capable terminal, and the plain URL otherwise*

    **Key Arguments**

    - ``url`` -- the address of the page
    - ``text`` -- the text the terminal shows for the link. Default: the URL.
    - ``stream`` -- the stream the link is written to. Default *sys.stdout*.

    **Return**

    - ``link`` -- the text to print

    **Usage**

    ```python
    from fundamentals.click_tools import docs_link

    print("Docs:", docs_link("https://fundamentals.readthedocs.io"))
    ```
    """
    if not supports_hyperlinks(stream):
        return url
    return OSC8_OPEN.format(url=url) + (text or url) + OSC8_CLOSE


def completion_command(
    progName: str | None = None, cls: type[click.Command] = click.Command
) -> click.Command:
    """*Return a ``completion bash|zsh|fish`` click command that prints the shell completion script*

    Add it to the program's top-level group. The script is the one click writes for the whole program.

    **Key Arguments**

    - ``progName`` -- the program name the script completes. Default: the name the program was run as.
    - ``cls`` -- the click command class, for example a rich-click command class. Default: *click.Command*.

    **Usage**

    ```python
    cli.add_command(completion_command())
    ```

    Then, for example in bash: ``eval "$(mypackage completion bash)"``.
    """

    @click.command("completion", cls=cls)
    @click.argument("shell", type=click.Choice(COMPLETION_SHELLS))
    @click.pass_context
    def completion(ctx, shell):
        """print the shell completion script (bash, zsh or fish)"""
        from click.shell_completion import get_completion_class

        rootCtx = ctx.find_root()
        thisProgName = progName or rootCtx.info_name
        completeVar = "_{}_COMPLETE".format(
            thisProgName.replace("-", "_").replace(".", "_").upper()
        )
        completionClass = get_completion_class(shell)
        click.echo(
            completionClass(rootCtx.command, {}, thisProgName, completeVar).source()
        )

    return completion


def configure_rich_click(stream: IO | None = None) -> None:
    """*Set rich-click to use colour only on a terminal, and never when ``NO_COLOR`` is set*

    Call it once, before the program runs. Log files never get colour codes, because the loggers do not use rich.

    **Key Arguments**

    - ``stream`` -- the stream help is written to. Default *sys.stdout*.

    **Usage**

    ```python
    configure_rich_click()
    cli()
    ```
    """
    import rich_click

    if _is_plain_output(stream):
        rich_click.rich_click.COLOR_SYSTEM = None
        rich_click.rich_click.FORCE_TERMINAL = False
