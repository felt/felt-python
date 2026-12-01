"""Exceptions for felt-python"""


class AuthError(Exception):
    """Class for authentication errors"""


class ExportFailedError(Exception):
    """A layer export failed"""

    def __init__(self, poll_endpoint: str):
        super().__init__(poll_endpoint)
        self.poll_endpoint = poll_endpoint

    def __str__(self):
        return f"The export failed: {self.poll_endpoint}"


class ExportTimeoutError(Exception):
    """A layer export didn't finish in time; poll `poll_endpoint` to keep waiting"""

    def __init__(self, poll_endpoint: str, timeout: float):
        super().__init__(poll_endpoint, timeout)
        self.poll_endpoint = poll_endpoint
        self.timeout = timeout

    def __str__(self):
        return (
            f"The {self.timeout:g} second timeout left no time for another poll "
            f"of the export. Poll {self.poll_endpoint} to keep waiting."
        )
