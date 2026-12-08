"""
*Tests that error text, mysql stderr, URL secrets and the connection user stay out of the logs of the script runner, yaml loader, connection setup and database modules (DY-2053)*
"""

import importlib
import logging
import queue
import subprocess
from unittest import mock

import pymysql
import pytest
import requests
import yaml

from fundamentals.mysql import database, setup_database_connection
from fundamentals.mysql._log_safety import describe_error

# THE PACKAGE __INIT__ REBINDS THE NAMES TO THE FUNCTIONS, HIDING THE SUBMODULES
RUNNER_MODULE = importlib.import_module("fundamentals.mysql.directory_script_runner")
YAML_MODULE = importlib.import_module("fundamentals.mysql.yaml_to_database")

SECRET = "hunter2-secret-value"
USER_NAME = "dbuser-private-name"
SCRIPT_NAME = "broken.sql"
STDERR_TEXT = (
    "ERROR 1062 (23000): Duplicate entry '%s' for key 'PRIMARY'\nERROR forged line"
    % SECRET
)
EXIT_CODE = 3
SCRIPT_MODES = ("wait", "delete", "background")
PUBLIC_IP = "93.184.216.34"


@pytest.fixture
def testLog(caplog):
    caplog.set_level(logging.DEBUG)
    return logging.getLogger("test_error_text_logging")


def logged_text(caplog, minLevel=logging.NOTSET):
    return "\n".join(
        record.getMessage() for record in caplog.records if record.levelno >= minLevel
    )


def finished_process(returncode, stderr=b""):
    """*a stand-in Popen process that has already exited*"""
    process = mock.Mock(returncode=returncode)
    process.poll.return_value = returncode
    process.communicate.return_value = (b"", stderr)
    return process


def run_failing_script(mode, tmp_path, log, stderr=STDERR_TEXT.encode()):
    """*run one script whose mysql client fails with `stderr`, in the given mode*"""
    scriptPath = tmp_path / SCRIPT_NAME
    scriptPath.write_text("SELECT 1;")

    def failingPopen(*args, **kwargs):
        if kwargs["stderr"] != subprocess.PIPE:
            kwargs["stderr"].write(stderr)
        return finished_process(EXIT_CODE, stderr)

    with mock.patch.object(RUNNER_MODULE, "Popen", side_effect=failingPopen):
        if mode == "background":
            pending = queue.SimpleQueue()
            pending.put(str(scriptPath))
            RUNNER_MODULE._run_pending_scripts(pending, ["mysql"], {}, log)
        else:
            RUNNER_MODULE.directory_script_runner(
                log=log,
                pathToScriptDirectory=str(tmp_path),
                databaseName="db",
                loginPath="lp",
                waitForResult="delete" if mode == "delete" else True,
            )


class TestFailedScriptLogging:
    @pytest.mark.parametrize("mode", SCRIPT_MODES)
    def test_logs_script_name_and_return_code_at_error_level(
        self, mode, tmp_path, testLog, caplog
    ):
        run_failing_script(mode, tmp_path, testLog)

        errors = [r for r in caplog.records if r.levelno == logging.ERROR]
        assert len(errors) == 1
        assert SCRIPT_NAME in errors[0].getMessage()
        assert "return code %d" % EXIT_CODE in errors[0].getMessage()

    @pytest.mark.parametrize("mode", SCRIPT_MODES)
    def test_keeps_stderr_text_out_of_records_at_info_and_above(
        self, mode, tmp_path, testLog, caplog
    ):
        run_failing_script(mode, tmp_path, testLog)

        assert SECRET not in logged_text(caplog, logging.INFO)

    @pytest.mark.parametrize("mode", SCRIPT_MODES)
    def test_logs_stderr_escaped_at_debug_level(self, mode, tmp_path, testLog, caplog):
        run_failing_script(mode, tmp_path, testLog)

        debugRecords = [r for r in caplog.records if r.levelno == logging.DEBUG]
        debugText = "\n".join(r.getMessage() for r in debugRecords)
        assert SECRET in debugText
        assert "\\nERROR forged line" in debugText
        assert not any("\nERROR forged line" in r.getMessage() for r in caplog.records)

    @pytest.mark.parametrize("mode", SCRIPT_MODES)
    def test_writes_no_stderr_text_to_stdout_or_stderr(
        self, mode, tmp_path, testLog, capsys
    ):
        run_failing_script(mode, tmp_path, testLog)

        captured = capsys.readouterr()
        assert SECRET not in captured.out + captured.err

    @pytest.mark.parametrize("mode", SCRIPT_MODES)
    def test_logs_only_the_end_of_a_very_long_stderr_at_debug_level(
        self, mode, tmp_path, testLog, caplog
    ):
        limit = RUNNER_MODULE.MAX_LOGGED_STDERR_BYTES
        stderr = b"HEADMARK" + b"x" * (limit * 2) + b"TAILMARK"

        run_failing_script(mode, tmp_path, testLog, stderr=stderr)

        debugText = logged_text(caplog)
        assert "TAILMARK" in debugText
        assert "HEADMARK" not in debugText
        assert len(debugText) < limit * 2

    @pytest.mark.parametrize("mode", SCRIPT_MODES)
    def test_caps_the_escaped_stderr_text_not_only_the_raw_bytes(
        self, mode, tmp_path, testLog, caplog
    ):
        limit = RUNNER_MODULE.MAX_LOGGED_STDERR_BYTES
        stderr = b"\x01" * limit

        run_failing_script(mode, tmp_path, testLog, stderr=stderr)

        stderrRecords = [r for r in caplog.records if "\\x01" in r.getMessage()]
        assert stderrRecords
        assert max(len(r.getMessage()) for r in stderrRecords) < limit * 2

    def test_logs_stderr_as_decoded_text_at_debug_level(
        self, tmp_path, testLog, caplog
    ):
        run_failing_script(
            "background", tmp_path, testLog, stderr="café ".encode() + b"\xff"
        )

        assert "café �" in logged_text(caplog)

    def test_describes_the_exception_of_a_failed_script_on_a_connection(
        self, tmp_path, testLog, caplog, capsys
    ):
        (tmp_path / SCRIPT_NAME).write_text("SELECT 1;")
        error = pymysql.err.IntegrityError(1062, "Duplicate entry '%s'" % SECRET)

        with mock.patch.object(
            RUNNER_MODULE, "execute_mysql_script", return_value=error
        ):
            RUNNER_MODULE.directory_script_runner(
                log=testLog, pathToScriptDirectory=str(tmp_path), dbConn=mock.Mock()
            )

        captured = capsys.readouterr()
        assert SECRET not in logged_text(caplog) + captured.out + captured.err
        assert SCRIPT_NAME in logged_text(caplog, logging.ERROR)
        assert "IntegrityError (MySQL error 1062)" in logged_text(caplog, logging.ERROR)


class TestScriptRunnerErrorText:
    @pytest.mark.parametrize("mode", ("wait", "background"))
    def test_describes_the_error_when_a_script_cannot_be_launched(
        self, mode, tmp_path, testLog, caplog
    ):
        scriptPath = tmp_path / SCRIPT_NAME
        scriptPath.write_text("SELECT 1;")
        error = PermissionError(13, "denied for '%s'" % SECRET, SECRET)

        with mock.patch.object(RUNNER_MODULE, "Popen", side_effect=error):
            if mode == "background":
                pending = queue.SimpleQueue()
                pending.put(str(scriptPath))
                RUNNER_MODULE._run_pending_scripts(pending, ["mysql"], {}, testLog)
            else:
                RUNNER_MODULE.directory_script_runner(
                    log=testLog,
                    pathToScriptDirectory=str(tmp_path),
                    databaseName="db",
                    loginPath="lp",
                )

        assert SECRET not in logged_text(caplog)
        assert "PermissionError" in logged_text(caplog, logging.ERROR)

    def test_logs_an_unexpected_error_of_a_background_script_without_its_text(
        self, tmp_path, testLog, caplog
    ):
        scriptName = "bad\nERROR forged.sql"
        scriptPath = tmp_path / scriptName
        scriptPath.write_text("SELECT 1;")
        pending = queue.SimpleQueue()
        pending.put(str(scriptPath))

        with mock.patch.object(
            RUNNER_MODULE, "Popen", side_effect=RuntimeError(SECRET)
        ):
            RUNNER_MODULE._run_pending_scripts(pending, ["mysql"], {}, testLog)

        errors = [r for r in caplog.records if r.levelno >= logging.ERROR]
        assert len(errors) == 1
        assert errors[0].exc_info is None
        assert SECRET not in errors[0].getMessage()
        assert "\n" not in errors[0].getMessage()
        assert "bad\\nERROR forged.sql" in errors[0].getMessage()
        assert "RuntimeError" in errors[0].getMessage()

    def test_keeps_the_traceback_of_an_unexpected_error_at_debug_level(
        self, tmp_path, testLog, caplog
    ):
        (tmp_path / SCRIPT_NAME).write_text("SELECT 1;")
        pending = queue.SimpleQueue()
        pending.put(str(tmp_path / SCRIPT_NAME))

        with mock.patch.object(
            RUNNER_MODULE, "Popen", side_effect=RuntimeError(SECRET)
        ):
            RUNNER_MODULE._run_pending_scripts(pending, ["mysql"], {}, testLog)

        tracebacks = [
            r for r in caplog.records if r.exc_info and r.levelno == logging.DEBUG
        ]
        assert len(tracebacks) == 1

    @pytest.mark.parametrize(
        "failingStep, name",
        (("poll", "poll"), ("kill", "kill"), ("wait", "wait")),
    )
    def test_describes_the_error_when_a_process_step_fails(
        self, failingStep, name, testLog, caplog
    ):
        process = mock.Mock(returncode=None)
        process.poll.return_value = None
        getattr(process, failingStep).side_effect = OSError(SECRET)

        RUNNER_MODULE._kill_and_reap(process, SCRIPT_NAME, testLog)

        warnings = logged_text(caplog, logging.WARNING)
        assert SECRET not in logged_text(caplog)
        assert "`%s` process %s failed: OSError" % (SCRIPT_NAME, name) in warnings

    def test_describes_the_error_when_a_script_cannot_be_renamed(
        self, tmp_path, testLog, caplog
    ):
        (tmp_path / SCRIPT_NAME).write_text("SELECT 1;")

        with mock.patch.object(RUNNER_MODULE.os, "rename", side_effect=OSError(SECRET)):
            RUNNER_MODULE._process_script_file(
                str(tmp_path), SCRIPT_NAME, "failed", testLog
            )

        assert SECRET not in logged_text(caplog)
        assert "OSError" in logged_text(caplog, logging.ERROR)


class TestUrlLogging:
    URL_SECRET = "pw-secret-pass"
    URL_WITH_SECRETS = "https://user:%s@example.com/p?token=%s" % (URL_SECRET, SECRET)

    def assert_no_secrets_logged(self, caplog):
        text = logged_text(caplog)
        assert SECRET not in text
        assert self.URL_SECRET not in text

    def test_logs_a_rejected_url_without_userinfo_or_query_string(
        self, testLog, caplog
    ):
        YAML_MODULE.unshorten_url(self.URL_WITH_SECRETS, testLog)

        self.assert_no_secrets_logged(caplog)
        assert "https://example.com/p" in logged_text(caplog, logging.WARNING)

    def test_logs_a_failed_lookup_without_the_query_string_or_error_text(
        self, testLog, caplog
    ):
        url = "https://example.com/p?token=%s" % SECRET
        error = requests.ConnectionError("failed to reach %s" % url)
        session = mock.MagicMock()
        session.__enter__.return_value = session
        session.head.side_effect = error

        with (
            mock.patch("requests.Session", return_value=session),
            mock.patch(
                "socket.getaddrinfo", return_value=[(2, 1, 6, "", (PUBLIC_IP, 0))]
            ),
        ):
            YAML_MODULE.unshorten_url(url, testLog)

        self.assert_no_secrets_logged(caplog)
        assert "ConnectionError" in logged_text(caplog, logging.WARNING)
        assert "https://example.com/p" in logged_text(caplog, logging.WARNING)

    def test_logs_a_redirect_loop_without_the_query_string(self, testLog, caplog):
        url = "https://example.com/p?token=%s" % SECRET
        redirect = mock.Mock(status_code=301, headers={"Location": url})
        session = mock.MagicMock()
        session.__enter__.return_value = session
        session.head.return_value = redirect

        with (
            mock.patch("requests.Session", return_value=session),
            mock.patch(
                "socket.getaddrinfo", return_value=[(2, 1, 6, "", (PUBLIC_IP, 0))]
            ),
        ):
            YAML_MODULE.unshorten_url(url, testLog)

        self.assert_no_secrets_logged(caplog)
        assert "too many redirects" in logged_text(caplog, logging.WARNING)

    def test_logs_a_malformed_url_without_its_text(self, testLog, caplog):
        YAML_MODULE.unshorten_url("http://[not-a-host/?token=%s" % SECRET, testLog)

        self.assert_no_secrets_logged(caplog)
        assert "could not unshorten url" in logged_text(caplog, logging.WARNING)


class TestYamlCommandLinePrints:
    @pytest.mark.parametrize("isFile", (True, False))
    def test_escapes_control_characters_in_the_printed_path(
        self, isFile, tmp_path, capsys
    ):
        target = tmp_path / ("evil\x1b[2Jname.yaml" if isFile else "evil\x1b[2Jdir")
        if isFile:
            target.write_text("")
        else:
            target.mkdir()
        arguments = {"<pathToYaml>": str(target), "--delete": False}
        setup = mock.Mock(return_value=(arguments, {}, mock.Mock(), mock.Mock()))

        with (
            mock.patch.object(YAML_MODULE, "tools") as tools,
            mock.patch("fundamentals.mysql.yaml_to_database", mock.Mock()),
        ):
            tools.return_value.setup = setup
            YAML_MODULE.main()

        printed = capsys.readouterr().out
        assert "\x1b" not in printed
        assert "\\x1b[2J" in printed


class TestConnectionFailureLogging:
    def run_failing_connection(self, tmp_path):
        settingsPath = tmp_path / "settings.yaml"
        settingsPath.write_text(
            yaml.safe_dump(
                {
                    "db": "unit_tests",
                    "host": "db.example.org",
                    "user": USER_NAME,
                    "password": "p",
                }
            )
        )
        error = pymysql.err.OperationalError(
            1045, "Access denied for user '%s'@'host' (%s)" % (USER_NAME, SECRET)
        )
        with mock.patch("pymysql.connect", side_effect=error):
            with pytest.raises(pymysql.err.OperationalError):
                setup_database_connection(pathToYamlFile=str(settingsPath))

    def test_omits_the_user_and_error_text_when_the_connection_fails(
        self, tmp_path, caplog
    ):
        caplog.set_level(logging.DEBUG)

        self.run_failing_connection(tmp_path)

        text = logged_text(caplog)
        assert USER_NAME not in text
        assert SECRET not in text

    def test_logs_the_database_host_and_error_description_when_the_connection_fails(
        self, tmp_path, caplog
    ):
        caplog.set_level(logging.DEBUG)

        self.run_failing_connection(tmp_path)

        critical = logged_text(caplog, logging.CRITICAL)
        assert "unit_tests" in critical
        assert "db.example.org" in critical
        assert "OperationalError (MySQL error 1045)" in critical


class TestCloseFailureLogging:
    def test_describes_the_error_when_closing_a_connection_fails(self, testLog, caplog):
        error = pymysql.err.OperationalError(2013, "Lost connection '%s'" % SECRET)
        connection = mock.Mock()
        connection.close.side_effect = error

        database(log=testLog)._close_quietly(connection)

        text = logged_text(caplog)
        assert SECRET not in text
        assert describe_error(error) in text


class TestPathLogging:
    BAD_PATH = "dir\nERROR forged line/x.sql"

    def assert_logged_on_one_line(self, caplog):
        assert "dir\\nERROR forged line" in logged_text(caplog)
        for record in caplog.records:
            assert "\n" not in record.getMessage()

    def test_escapes_the_path_when_a_script_cannot_be_opened(self, testLog, caplog):
        with pytest.raises(IOError):
            RUNNER_MODULE.execute_mysql_script(
                pathToScript="/nonexistent/" + self.BAD_PATH,
                dbConn=mock.Mock(),
                log=testLog,
            )

        self.assert_logged_on_one_line(caplog)

    def test_escapes_the_paths_when_a_script_is_moved(self, tmp_path, testLog, caplog):
        scriptName = "bad\nERROR forged line.sql"
        (tmp_path / scriptName).write_text("SELECT 1;")

        RUNNER_MODULE._process_script_file(str(tmp_path), scriptName, "done", testLog)

        assert "bad\\nERROR forged line.sql" in logged_text(caplog)
        for record in caplog.records:
            assert "\n" not in record.getMessage()

    def test_escapes_the_path_when_a_yaml_file_cannot_be_opened(
        self, tmp_path, testLog, caplog
    ):
        yaml2db = YAML_MODULE.yaml_to_database(log=testLog, dbConn=mock.Mock())

        with pytest.raises(IOError):
            yaml2db.add_yaml_file_content_to_database(
                filepath=str(tmp_path / self.BAD_PATH)
            )

        self.assert_logged_on_one_line(caplog)

    def test_escapes_the_path_when_a_yaml_file_has_no_table(
        self, tmp_path, testLog, caplog
    ):
        yamlPath = tmp_path / "dir\nERROR forged line.yaml"
        yamlPath.write_text("title: a title\n")
        yaml2db = YAML_MODULE.yaml_to_database(log=testLog, dbConn=mock.Mock())

        yaml2db.add_yaml_file_content_to_database(filepath=str(yamlPath))

        assert "dir\\nERROR forged line.yaml" in logged_text(caplog)
        for record in caplog.records:
            assert "\n" not in record.getMessage()

    @pytest.mark.parametrize("failure", ("unreadable", "not a dictionary"))
    def test_escapes_the_settings_path_in_the_connection_setup_logs(
        self, failure, tmp_path, caplog
    ):
        caplog.set_level(logging.DEBUG)
        settingsPath = tmp_path / "dir\nERROR forged line.yaml"
        if failure == "not a dictionary":
            settingsPath.write_text("- a list\n")

        with pytest.raises((OSError, ValueError)):
            setup_database_connection(pathToYamlFile=str(settingsPath))

        assert "dir\\nERROR forged line.yaml" in logged_text(caplog)
        for record in caplog.records:
            assert "\n" not in record.getMessage()

    def test_escapes_the_database_and_host_in_the_connecting_log(
        self, tmp_path, caplog
    ):
        caplog.set_level(logging.DEBUG)
        settingsPath = tmp_path / "settings.yaml"
        settingsPath.write_text(
            yaml.safe_dump(
                {"db": "d\nb", "host": "h\nost", "user": "u", "password": "p"}
            )
        )

        with mock.patch("pymysql.connect", side_effect=OSError("down")):
            with pytest.raises(OSError):
                setup_database_connection(pathToYamlFile=str(settingsPath))

        connecting = [
            r.getMessage() for r in caplog.records if "connecting" in r.getMessage()
        ]
        assert connecting == ["connecting to the d\\nb database on h\\nost"]
