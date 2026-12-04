# Click entry point

This page shows how a package builds its command line with [click](https://click.palletsprojects.com) and [rich-click](https://ewels.github.io/rich-click/) instead of docopt. It is for package authors who use `fundamentals.tools` today.

The click entry point is opt-in. `tools(docString=...)` and the docopt path stay unchanged, and they stay the default.

## What you get

The `fundamentals.click_tools` module gives you:

- `shared_options`: adds `-s/--settings <pathToSettingsFile>` and `-V/--verbose` to a command.
- `settings_option` and `verbose_option`: add only one of the two.
- `version_option(distributionName)`: adds `-v/--version`, which prints `v<version>` from the installed distribution (or `v?` if it is not installed, as for the example below).
- `click_tools(ctx=..., projectName=...)`: the settings, logger and database setup of `tools`, for a click command. `setup()` returns `(arguments, settings, log, dbConn)`, as `tools.setup()` does.
- `arguments_from_context(ctx)`: a docopt-style arguments dictionary for the command being run, so code written for docopt keeps working.
- `docs_link(url, text=None)`: a clickable OSC 8 terminal hyperlink, or the plain URL when the output is not a terminal, `NO_COLOR` is set, or `TERM` is `dumb`. A terminal cannot report whether it supports OSC 8, so a terminal without support shows the link text without the link.
- `completion_command()`: a `completion bash|zsh|fish` command that prints the shell completion script for your program.
- `configure_rich_click()`: sets rich-click to use colour only on a terminal, and never when `NO_COLOR` is set.

`click_tools` runs the same code as `tools`, so it finds the settings file in the same order:

1. the file given with `-s/--settings`;
2. `<projectName>.yaml` in the current folder;
3. `~/.config/<projectName>/<projectName>.yaml`;
4. if none exists, a copy of the package's `default_settings.yaml` (or `defaultSettingsFile`) is made at `~/.config/<projectName>/<projectName>.yaml`.

An `init` command creates the settings file, in `<workspaceDirectory>` if that argument is given. With `quitIfRunning=True` (the default) the program exits if the same command is already running.

The search for `advanced_settings.yaml` and `default_settings.yaml` starts in the folder of the module that defines the click command. Pass `hostFile` to start it somewhere else.

## Example

Save this as `mypackage_cli.py`, with a `default_settings.yaml` file in the same folder:

```python
import rich_click as click

from fundamentals.click_tools import (
    click_tools,
    completion_command,
    configure_rich_click,
    docs_link,
    shared_options,
    version_option,
)


@click.group()
@version_option(distributionName="mypackage")
def cli():
    """mypackage does things"""


@cli.command()
@shared_options
@click.argument("workspace", metavar="<workspaceDirectory>", required=False)
@click.pass_context
def run(ctx, **kwargs):
    """run the thing"""
    arguments, settings, log, dbConn = click_tools(ctx=ctx, projectName="mypackage").setup()
    print(f"workspace: {arguments['<workspaceDirectory>']}")
    print(f"docs: {docs_link('https://fundamentals.readthedocs.io')}")


cli.add_command(completion_command())

if __name__ == "__main__":
    configure_rich_click()
    cli()
```

Run it:

```bash
mkdir -p ~/.config/mypackage
python mypackage_cli.py run my_workspace
```

If no settings file exists, the first run copies `default_settings.yaml` to `~/.config/mypackage/mypackage.yaml`. The `~/.config/mypackage` folder must exist first, as with `tools`. The output ends with:

```text
workspace: my_workspace
docs: https://fundamentals.readthedocs.io
```

## Arguments dictionary

`arguments_from_context` gives one key for every command, option and argument in the program, as docopt does:

- a command name is `True` when it is part of the command being run, and `False` otherwise;
- an option uses its first long name, for example `--settings`, or its short name when it has no long one;
- an argument uses its `metavar` when that is written as `<name>` or `[<name>]`, and `<name>` otherwise.

Give an argument a `metavar` such as `<workspaceDirectory>` to keep the docopt key. click makes argument names lower case, so the `metavar` is the only way to keep a mixed-case key.

An option set on a parent command keeps its value when the subcommand leaves the same option unset. This lets a flag go before or after the subcommand name, as docopt allows.

## Verbose output

`-V/--verbose` changes the console log level only when you pass `verboseLogLevel`, for example `click_tools(ctx=ctx, projectName="mypackage", verboseLogLevel="DEBUG")`. Without it, the log level is `logLevel` (default `WARNING`), as with `tools`.

## Shell completion

Add `completion_command()` to your top-level group. Completion works for a program installed as a console script (a `[project.scripts]` entry in `pyproject.toml`), here called `mypackage`. Each user adds one line to their shell profile.

For bash, add this line to `~/.bashrc`:

```bash
eval "$(mypackage completion bash)"
```

For zsh, add this line to `~/.zshrc`:

```zsh
eval "$(mypackage completion zsh)"
```

For fish, add this line to `~/.config/fish/config.fish`:

```fish
mypackage completion fish | source
```
