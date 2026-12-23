from flask import current_app

from .calendar import SP


class DecisionError(ValueError):
    """A rejected decision whose evidence must commit, including failed OTP attempts."""

    def __init__(self, code: str, status: int = 409):
        super().__init__(code)
        self.status = status


def decision_time():
    clock = current_app.config["QUOTE_CLOCK"]()
    if clock.utcoffset() is None:
        raise DecisionError("CALENDAR_UNAVAILABLE")
    return clock.astimezone(SP)
