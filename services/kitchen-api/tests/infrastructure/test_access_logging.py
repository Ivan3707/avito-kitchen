import logging
from io import StringIO

import pytest
from uvicorn.protocols.utils import get_path_with_query_string

from app.core.access_logging import (
    QueryFreeAccessFilter,
    install_query_free_access_filter,
)

pytestmark = pytest.mark.unit
SENTINEL = "SYNTHETIC_CREDENTIAL_VALUE"


def test_uvicorn_access_log_omits_query_string():
    path = get_path_with_query_string(
        {
            "path": "/api/v1/auth/refresh",
            "query_string": f"refresh_token={SENTINEL}&other={SENTINEL}".encode(),
        }
    )
    assert SENTINEL in path
    record = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        1,
        '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1:1234", "POST", path, "1.1", 401),
        None,
    )
    assert QueryFreeAccessFilter().filter(record)
    assert record.getMessage() == (
        '127.0.0.1:1234 - "POST /api/v1/auth/refresh HTTP/1.1" 401'
    )
    assert SENTINEL not in record.getMessage()


def test_filter_is_installed_once_and_keeps_other_loggers_unchanged():
    install_query_free_access_filter()
    install_query_free_access_filter()
    logger = logging.getLogger("uvicorn.access")
    assert (
        sum(isinstance(item, QueryFreeAccessFilter) for item in logger.filters)
        == 1
    )
    error = logging.LogRecord(
        "uvicorn.error",
        logging.ERROR,
        __file__,
        1,
        "Technical failure: %s",
        ("synthetic detail",),
        None,
    )
    assert QueryFreeAccessFilter().filter(error)
    assert error.getMessage() == "Technical failure: synthetic detail"


def test_installed_access_logger_keeps_status_without_synthetic_credential():
    from app import main  # noqa: F401 - importing the app installs its filter

    logger = logging.getLogger("uvicorn.access")
    assert any(
        isinstance(item, QueryFreeAccessFilter) for item in logger.filters
    )
    stream = StringIO()
    handler = logging.StreamHandler(stream)
    logger.addHandler(handler)
    previous_level = logger.level
    logger.setLevel(logging.INFO)
    try:
        logger.info(
            '%s - "%s %s HTTP/%s" %d',
            "127.0.0.1:1234",
            "POST",
            f"/api/v1/auth/refresh?refresh_token={SENTINEL}",
            "1.1",
            401,
        )
    finally:
        logger.removeHandler(handler)
        logger.setLevel(previous_level)
    assert 'POST /api/v1/auth/refresh HTTP/1.1" 401' in stream.getvalue()
    assert SENTINEL not in stream.getvalue()
