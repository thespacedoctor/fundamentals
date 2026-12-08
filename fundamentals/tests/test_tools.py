import unittest
from collections import OrderedDict


class test_ordered_load(unittest.TestCase):

    def test_returns_ordered_dict_with_keys_in_file_order(self):
        from fundamentals.tools import ordered_load

        stream = "zebra: 1\napple: 2\nmango: 3\n"

        settings = ordered_load(stream)

        self.assertIsInstance(settings, OrderedDict)
        self.assertEqual(list(settings.keys()), ["zebra", "apple", "mango"])

    def test_refuses_to_construct_python_objects(self):
        import yaml
        from fundamentals.tools import ordered_load

        stream = "x: !!python/object/apply:os.getcwd []\n"

        with self.assertRaises(yaml.constructor.ConstructorError):
            ordered_load(stream)


class test_tools_arguments(unittest.TestCase):

    def test_accepts_argument_values_with_backslashes_and_quotes(self):
        from fundamentals import tools

        arguments = {"--foo": "abc\\", "<x>": "a'b", "<path-to>": "c"}

        su = tools(
            arguments=arguments, docString="", quitIfRunning=False, createLogger=False
        )

        self.assertEqual(su.setup()[0], arguments)

    def test_does_not_execute_code_in_argument_names_or_values(self):
        import builtins
        from fundamentals import tools

        marker = "fundamentals_exec_marker"
        self.addCleanup(lambda: vars(builtins).pop(marker, None))
        arguments = {
            "x = 1; import builtins; setattr(builtins, '%s', 1) #" % marker: "v",
            "--bar": "'; import builtins; setattr(builtins, '%s', 1) #" % marker,
        }

        tools(
            arguments=arguments, docString="", quitIfRunning=False, createLogger=False
        )

        self.assertFalse(hasattr(builtins, marker))


class test_tools_logger(unittest.TestCase):

    def _assert_is_console_logger(self, log, level):
        import logging

        rootHandlers = logging.getLogger().handlers
        consoleHandlers = [
            h
            for h in rootHandlers
            if type(h) is logging.StreamHandler and h.level == level
        ]
        self.assertIsInstance(log, logging.Logger)
        self.assertEqual(len(consoleHandlers), 1)
        self.assertEqual(logging.getLogger().level, level)

    def test_falls_back_to_console_logger_when_logger_argument_is_set(self):
        import logging
        from unittest import mock
        from fundamentals import tools

        with mock.patch("fundamentals.tools.dl.setup_dryx_logging") as loggingMock:
            su = tools(
                arguments={"--logger": "x"},
                docString="",
                quitIfRunning=False,
                logLevel="WARNING",
            )

        loggingMock.assert_not_called()
        self._assert_is_console_logger(su.setup()[2], logging.WARNING)

    def test_falls_back_to_console_logger_when_no_argument_names_a_settings_file(
        self,
    ):
        import logging
        import tempfile
        from unittest import mock
        from fundamentals import tools

        with tempfile.TemporaryDirectory() as tmpDir:
            with open(tmpDir + "/advanced_settings.yaml", "w") as stream:
                stream.write("logging settings:\n    version: 1\n")
            callerFrame = (None, tmpDir + "/caller.py")

            with mock.patch("fundamentals.tools.inspect.stack") as stackMock:
                stackMock.return_value = [None, callerFrame]
                with mock.patch(
                    "fundamentals.tools.dl.setup_dryx_logging"
                ) as loggingMock:
                    su = tools(
                        arguments={},
                        docString="",
                        quitIfRunning=False,
                        logLevel="ERROR",
                    )

        loggingMock.assert_not_called()
        self._assert_is_console_logger(su.setup()[2], logging.ERROR)

    def test_builds_logger_from_settings_file_when_it_has_logging_settings(self):
        import os
        from unittest import mock
        from fundamentals import tools

        settingsFile = (
            os.path.dirname(os.path.dirname(__file__)) + "/test_settings.yaml"
        )

        with mock.patch("fundamentals.tools.dl.setup_dryx_logging") as loggingMock:
            su = tools(
                arguments={"settingsFile": settingsFile},
                docString="",
                quitIfRunning=False,
            )

        loggingMock.assert_called_once_with(yaml_file=settingsFile)
        self.assertIs(su.setup()[2], loggingMock.return_value)


class test_tools_settings_file_choice(unittest.TestCase):

    def _write_settings(self, tmpDir, name, marker):
        import os

        path = os.path.join(tmpDir, name)
        with open(path, "w") as stream:
            stream.write("logging settings:\n    version: 1\nmarker: %s\n" % marker)
        return path

    def test_reads_settings_and_builds_logger_from_the_same_file_when_two_keys_are_given(
        self,
    ):
        import tempfile
        from unittest import mock
        from fundamentals import tools

        with tempfile.TemporaryDirectory() as tmpDir:
            firstFile = self._write_settings(tmpDir, "first.yaml", "first")
            secondFile = self._write_settings(tmpDir, "second.yaml", "second")
            arguments = {"<settingsFile>": firstFile, "settingsFile": secondFile}

            with mock.patch("fundamentals.tools.dl.setup_dryx_logging") as loggingMock:
                su = tools(arguments=arguments, docString="", quitIfRunning=False)

        settingsUsed = su.setup()[1]["marker"]
        loggerFile = loggingMock.call_args.kwargs["yaml_file"]
        self.assertEqual(
            loggerFile, {"first": firstFile, "second": secondFile}[settingsUsed]
        )


TUNNEL_YAML = """
database settings:
    db: d
    host: 127.0.0.1
    user: u
    password: p
    tunnel: %s
"""

TUNNEL_DICT_YAML = """
        remote user: monster
        remote ip: psweb.example.ac.uk
        remote datbase host: dormammu
        port: 9006
"""


class test_tools_tunnel(unittest.TestCase):

    def _build_tools(self, tunnelValue, configureConnect=None):
        import os
        import tempfile
        from unittest import mock
        from fundamentals import tools

        with tempfile.TemporaryDirectory() as tmpDir:
            settingsFile = os.path.join(tmpDir, "settings.yaml")
            with open(settingsFile, "w") as stream:
                stream.write(TUNNEL_YAML % tunnelValue)
            with mock.patch("pymysql.connect") as connectMock:
                if configureConnect:
                    configureConnect(connectMock)
                su = tools(
                    arguments={"settingsFile": settingsFile},
                    docString="",
                    quitIfRunning=False,
                )
        return su, connectMock

    def _assert_tunnel_closed_when_connecting_fails(self, configureConnect):
        from unittest import mock

        with (
            mock.patch(
                "fundamentals.tools.setup_ssh_tunnel", return_value="/tmp/t/mysql.sock"
            ),
            mock.patch("fundamentals.tools.close_ssh_tunnel") as closeMock,
        ):
            with self.assertRaises(RuntimeError):
                self._build_tools("\n" + TUNNEL_DICT_YAML, configureConnect)

        closeMock.assert_called_once()
        self.assertEqual(closeMock.call_args.args[0], "/tmp/t/mysql.sock")

    def test_closes_the_tunnel_when_the_database_connection_fails(self):
        def failToConnect(connectMock):
            connectMock.side_effect = RuntimeError("refused")

        self._assert_tunnel_closed_when_connecting_fails(failToConnect)

    def test_closes_the_tunnel_when_setting_autocommit_fails(self):
        def failAutocommit(connectMock):
            connectMock.return_value.autocommit.side_effect = RuntimeError("boom")

        self._assert_tunnel_closed_when_connecting_fails(failAutocommit)

    def _autocommit_failure_with_close(self, closeError=None):
        from unittest import mock

        events = []

        def failAutocommit(connectMock):
            connection = connectMock.return_value
            connection.autocommit.side_effect = RuntimeError("boom")

            def closeConnection():
                events.append("connection closed")
                if closeError:
                    raise closeError

            connection.close.side_effect = closeConnection

        with (
            mock.patch(
                "fundamentals.tools.setup_ssh_tunnel", return_value="/tmp/t/mysql.sock"
            ),
            mock.patch(
                "fundamentals.tools.close_ssh_tunnel",
                side_effect=lambda *args: events.append("tunnel closed"),
            ),
        ):
            with self.assertRaises(RuntimeError) as context:
                self._build_tools("\n" + TUNNEL_DICT_YAML, failAutocommit)
        return events, context.exception

    def test_closes_the_connection_before_the_tunnel_when_autocommit_fails(self):
        events, _ = self._autocommit_failure_with_close()

        self.assertEqual(events, ["connection closed", "tunnel closed"])

    def test_still_closes_the_tunnel_and_raises_the_original_error_when_close_fails(
        self,
    ):
        events, error = self._autocommit_failure_with_close(OSError("gone"))

        self.assertEqual(events, ["connection closed", "tunnel closed"])
        self.assertEqual(str(error), "boom")

    def test_leaves_the_tunnel_open_when_the_connection_succeeds(self):
        from unittest import mock

        with (
            mock.patch(
                "fundamentals.tools.setup_ssh_tunnel", return_value="/tmp/t/mysql.sock"
            ),
            mock.patch("fundamentals.tools.close_ssh_tunnel") as closeMock,
        ):
            self._build_tools("\n" + TUNNEL_DICT_YAML)

        closeMock.assert_not_called()

    def test_connects_through_the_tunnel_unix_socket(self):
        from unittest import mock

        with mock.patch(
            "fundamentals.tools.setup_ssh_tunnel", return_value="/tmp/t/mysql.sock"
        ) as tunnelMock:
            su, connectMock = self._build_tools("\n" + TUNNEL_DICT_YAML)

        self.assertEqual(tunnelMock.call_args.kwargs["tunnelParameters"]["port"], 9006)
        self.assertEqual(
            connectMock.call_args.kwargs["unix_socket"], "/tmp/t/mysql.sock"
        )
        self.assertNotIn("port", connectMock.call_args.kwargs)
        self.assertIs(su.setup()[3], connectMock.return_value)

    def test_does_not_start_a_tunnel_when_tunnel_is_false(self):
        from unittest import mock

        with mock.patch("fundamentals.tools.setup_ssh_tunnel") as tunnelMock:
            su, connectMock = self._build_tools("false")

        tunnelMock.assert_not_called()
        connectMock.assert_called_once()

    def test_raises_tunnel_error_when_tunnel_is_true_without_a_config(self):
        from fundamentals.ssh_tunnel import tunnel_error

        with self.assertRaises(tunnel_error):
            self._build_tools("true")

    def test_raises_tunnel_error_rather_than_exiting_when_tunnel_never_connects(self):
        from unittest import mock
        from fundamentals.ssh_tunnel import tunnel_error

        with (
            mock.patch("fundamentals.ssh_tunnel.Popen"),
            mock.patch(
                "fundamentals.ssh_tunnel.is_unix_socket_open", return_value=False
            ),
            mock.patch("fundamentals.ssh_tunnel.time.sleep"),
        ):
            with self.assertRaises(tunnel_error):
                self._build_tools("\n" + TUNNEL_DICT_YAML)


class test_tools_settings_files(unittest.TestCase):

    def test_closes_the_settings_file_it_reads(self):
        import gc
        import os
        import warnings
        from fundamentals import tools

        settingsFile = (
            os.path.dirname(os.path.dirname(__file__)) + "/test_settings.yaml"
        )

        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always", ResourceWarning)
            tools(
                arguments={"settingsFile": settingsFile},
                docString="",
                quitIfRunning=False,
                createLogger=False,
            )
            gc.collect()

        unclosed = [w for w in caught if issubclass(w.category, ResourceWarning)]
        self.assertEqual(unclosed, [])

    def _create_default_settings(self, copyEffect):
        import os
        import tempfile
        from unittest import mock
        from fundamentals import tools

        with tempfile.TemporaryDirectory() as tmpDir:
            self.settingsPath = tmpDir + "/.config/proj/proj.yaml"
            previousDirectory = os.getcwd()
            os.chdir(tmpDir)
            try:
                with (
                    mock.patch.dict(os.environ, {"HOME": tmpDir}),
                    mock.patch(
                        "fundamentals.tools.shutil.copyfile", side_effect=copyEffect
                    ),
                ):
                    tools(
                        arguments={"settingsFile": None},
                        docString="",
                        projectName="proj",
                        quitIfRunning=False,
                        createLogger=False,
                    )
            finally:
                os.chdir(previousDirectory)

    def test_raises_oserror_and_logs_the_path_when_settings_cannot_be_created(self):
        with self.assertLogs("fundamentals.tools", level="ERROR") as logged:
            with self.assertRaises(OSError):
                self._create_default_settings(PermissionError(13, "Permission denied"))

        self.assertIn(self.settingsPath, "\n".join(logged.output))
        self.assertIn("Permission denied", "\n".join(logged.output))

    def test_does_not_swallow_errors_that_are_not_oserrors(self):
        with self.assertRaises(ValueError):
            self._create_default_settings(ValueError("not an os error"))


class test_tools_without_home_variable(unittest.TestCase):

    def _create_default_settings_without_home(self, tmpDir):
        import os
        from unittest import mock
        from fundamentals import tools

        with open(tmpDir + "/default_settings.yaml", "w") as stream:
            stream.write("filename: /Users/Dave/.config/proj/proj.log\n")
        os.makedirs(tmpDir + "/.config/proj")
        callerFrame = (None, tmpDir + "/caller.py")
        previousDirectory = os.getcwd()
        os.chdir(tmpDir)
        try:
            with (
                mock.patch.dict(os.environ),
                mock.patch("os.path.expanduser", return_value=tmpDir),
                mock.patch("fundamentals.tools.inspect.stack") as stackMock,
            ):
                os.environ.pop("HOME", None)
                os.environ.pop("USERPROFILE", None)
                stackMock.return_value = [None, callerFrame]
                tools(
                    arguments={"settingsFile": None},
                    docString="",
                    projectName="proj",
                    quitIfRunning=False,
                    createLogger=False,
                )
        finally:
            os.chdir(previousDirectory)

    def test_creates_default_settings_under_user_home_when_home_is_unset(self):
        import os
        import tempfile

        with tempfile.TemporaryDirectory() as tmpDir:
            self._create_default_settings_without_home(tmpDir)

            self.assertTrue(os.path.exists(tmpDir + "/.config/proj/proj.yaml"))

    def test_replaces_template_home_with_user_home_when_home_is_unset(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmpDir:
            self._create_default_settings_without_home(tmpDir)

            with open(tmpDir + "/.config/proj/proj.yaml") as stream:
                written = stream.read()

        self.assertEqual(written, f"filename: {tmpDir}/.config/proj/proj.log\n")


class test_tools_settings_added_message(unittest.TestCase):

    @staticmethod
    def _write_default_settings(source, destination):
        import os

        os.makedirs(os.path.dirname(destination), exist_ok=True)
        with open(destination, "w") as stream:
            stream.write("marker: default\n")

    def _run_default_settings_creation(self, isTty, environment):
        import io
        import os
        import tempfile
        from contextlib import redirect_stdout
        from unittest import mock
        from fundamentals import tools

        class FakeStdout(io.StringIO):
            def isatty(self):
                return isTty

        output = FakeStdout()
        with tempfile.TemporaryDirectory() as tmpDir:
            tmpDir = os.path.realpath(tmpDir)
            os.makedirs(tmpDir + "/work")
            previousDirectory = os.getcwd()
            os.chdir(tmpDir + "/work")
            try:
                with (
                    mock.patch.dict(os.environ, {"HOME": tmpDir, **environment}),
                    mock.patch(
                        "fundamentals.tools.shutil.copyfile",
                        side_effect=self._write_default_settings,
                    ),
                    redirect_stdout(output),
                ):
                    if "NO_COLOR" not in environment:
                        os.environ.pop("NO_COLOR", None)
                    tools(
                        arguments={"settingsFile": None},
                        docString="",
                        projectName="proj",
                        quitIfRunning=False,
                        createLogger=False,
                    )
            finally:
                os.chdir(previousDirectory)
        return output.getvalue()

    def test_shows_the_settings_path_relative_to_the_home_folder_not_the_absolute_path(
        self,
    ):
        printed = self._run_default_settings_creation(False, {})

        self.assertIn("'~/.config/proj/proj.yaml'", printed)

    def test_shows_the_settings_path_relative_to_the_current_folder_when_it_is_below_it(
        self,
    ):
        import io
        import os
        import tempfile
        from contextlib import redirect_stdout
        from unittest import mock
        from fundamentals import tools

        output = io.StringIO()
        with tempfile.TemporaryDirectory() as tmpDir:
            tmpDir = os.path.realpath(tmpDir)
            previousDirectory = os.getcwd()
            os.chdir(tmpDir)
            try:
                with (
                    mock.patch.dict(os.environ, {"HOME": tmpDir}),
                    mock.patch(
                        "fundamentals.tools.shutil.copyfile",
                        side_effect=self._write_default_settings,
                    ),
                    redirect_stdout(output),
                ):
                    tools(
                        arguments={"settingsFile": None},
                        docString="",
                        projectName="proj",
                        quitIfRunning=False,
                        createLogger=False,
                    )
            finally:
                os.chdir(previousDirectory)

        self.assertIn("to '.config/proj/proj.yaml'.", output.getvalue())

    def test_colours_the_header_like_the_rich_click_usage_heading_on_a_terminal(self):
        printed = self._run_default_settings_creation(True, {})

        self.assertTrue(
            printed.startswith("\x1b[33mDefault settings have been added\x1b[0m")
        )

    def test_has_no_colour_codes_off_a_terminal(self):
        printed = self._run_default_settings_creation(False, {})

        self.assertNotIn("\x1b[", printed)

    def test_has_no_colour_codes_when_no_color_is_set(self):
        printed = self._run_default_settings_creation(True, {"NO_COLOR": "1"})

        self.assertNotIn("\x1b[", printed)
