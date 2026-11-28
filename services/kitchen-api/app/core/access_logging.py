import logging


class QueryFreeAccessFilter(logging.Filter):
    """Remove query strings from Uvicorn 0.52.4 access log records."""

    def filter(self, record: logging.LogRecord) -> bool:
        if (
            record.name == "uvicorn.access"
            and isinstance(record.args, tuple)
            and len(record.args) == 5
            and isinstance(record.args[2], str)
        ):
            path = record.args[2].partition("?")[0]
            record.args = (*record.args[:2], path, *record.args[3:])
        return True


def install_query_free_access_filter() -> None:
    access_logger = logging.getLogger("uvicorn.access")
    if not any(
        isinstance(item, QueryFreeAccessFilter)
        for item in access_logger.filters
    ):
        access_logger.addFilter(QueryFreeAccessFilter())
