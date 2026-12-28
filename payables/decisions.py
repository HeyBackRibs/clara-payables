from flask import current_app, request

from .calendar import SP


class DecisionError(ValueError):
    """A rejected decision whose evidence must commit, including failed OTP attempts."""

    def __init__(self, code: str, status: int = 409):
        super().__init__(code)
        self.status = status


EXECUTION_PATHS = ("batch", "member", "individual", "schedule", "retry")
PAUSED = "EXECUTION_PAUSED_BY_FLAG"


def execution_denial(path, enabled, scheduling=False, *, paused=False):
    """The master always wins, including on a previously paused schedule."""
    if path not in EXECUTION_PATHS:
        raise ValueError("Unknown payment operation")
    if not enabled:
        return PAUSED
    if path in ("schedule", "retry") and (not scheduling or paused):
        return "SCHEDULING_DISABLED"
    return None


def require_boleto_request(form=None):
    """An alternate rail cannot be smuggled alongside an authorized boleto."""
    for fields in (request.args, request.form if form is None else form):
        if "pix_key" in fields or "pix" in fields.getlist("rail"):
            raise DecisionError("PIX_RAIL_DISABLED", 400)
        if "utility_bill" in fields.getlist("rail"):
            raise DecisionError("UNSUPPORTED_UTILITY_BILL", 400)


def decision_time():
    clock = current_app.config["QUOTE_CLOCK"]()
    if clock.utcoffset() is None:
        raise DecisionError("CALENDAR_UNAVAILABLE")
    return clock.astimezone(SP)
