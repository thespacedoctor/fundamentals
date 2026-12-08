#!/usr/local/bin/python
# encoding: utf-8
"""
*Given a yaml settings file containing database connection details, setup and return the db connector*

Author
: David Young
"""

from fundamentals import tools
from fundamentals.mysql._log_safety import describe_error, escape_for_log
from builtins import str
import os
import yaml

try:
    yaml.warnings({"YAMLLoadWarning": False})
except:
    pass
os.environ["TERM"] = "vt100"


def setup_database_connection(pathToYamlFile):
    """*Start a database connection using settings in yaml file*

    Given the location of a YAML dictionary containing database credientials, this function will setup and return the connection*

    **Key Arguments**

    - ``pathToYamlFile`` -- path to the YAML dictionary.


    **Return**

    - ``dbConn`` -- connection to the MySQL database.


    **Raises**

    - ``OSError`` -- if the settings file cannot be read.
    - ``yaml.YAMLError`` -- if the settings file is not valid YAML.
    - ``ValueError`` -- if the settings file does not contain a dictionary.
    - the original ``pymysql`` exception if the connection cannot be established.


    **Usage**

    The settings file should be in this form, with all keyword values set:

    ```yaml
    db: unit_tests
    host: localhost
    user: utuser
    password: utpass
    ```

    And here's how to generate the connection object:

    ```python
    from fundamentals.mysql import setup_database_connection
    dbConn = setup_database_connection(
        pathToYamlFile=pathToMyYamlFile
    )
    ```

    """
    import logging
    import pymysql as ms

    # IMPORT THE YAML CONNECTION DICTIONARY
    try:
        logging.info(
            "importing the yaml database connection dictionary from "
            + escape_for_log(pathToYamlFile)
        )
        with open(pathToYamlFile, "r") as stream:
            connDict = yaml.safe_load(stream)
    except (OSError, yaml.YAMLError):
        logging.critical(
            "could not load the connect dictionary from "
            + escape_for_log(pathToYamlFile)
        )
        raise
    if not isinstance(connDict, dict):
        message = "the settings file " + pathToYamlFile + " must contain a dictionary"
        logging.critical(escape_for_log(message))
        raise ValueError(message)
    # ESTABLISH A DB CONNECTION
    try:
        logging.info(
            "connecting to the %s database on %s"
            % (escape_for_log(connDict["db"]), escape_for_log(connDict["host"]))
        )
        dbConn = ms.connect(
            host=connDict["host"],
            user=connDict["user"],
            passwd=connDict["password"],
            db=connDict["db"],
            use_unicode=True,
            charset="utf8",
            local_infile=1,
            client_flag=ms.constants.CLIENT.MULTI_STATEMENTS,
            connect_timeout=36000,
        )
        dbConn.autocommit(True)
    except Exception as e:
        logging.critical(
            "could not connect to the %s database on %s : %s"
            % (
                escape_for_log(connDict["db"]),
                escape_for_log(connDict["host"]),
                describe_error(e),
            )
        )
        raise
    return dbConn


# use the tab-trigger below for new function
# xt-def-function
