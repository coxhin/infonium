import logging
import re

# The logger by which uvicorn writes a line for each request it answers, the request's path and
# query among it.
ACCESS_LOGGER = "uvicorn.access"
HIDDEN = "hidden"


class ValueHidden(logging.Filter):
    # Keeps what one parameter of a query holds out of the lines a logger writes, where it opens
    # something to whoever holds the address: the line says that the parameter was given, and
    # not what it held.
    def __init__(self, parameter: str) -> None:
        super().__init__()
        self.value = re.compile(rf"(?<=[?&]{re.escape(parameter)}=)[^&#\s]*")

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = self.value.sub(HIDDEN, record.msg)
        if isinstance(record.args, tuple):
            record.args = tuple(
                self.value.sub(HIDDEN, part) if isinstance(part, str) else part
                for part in record.args
            )
        return True
