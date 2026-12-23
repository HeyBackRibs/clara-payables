class DecisionError(ValueError):
    """A rejected decision whose evidence must commit, including failed OTP attempts."""

    def __init__(self, code: str, status: int = 409):
        super().__init__(code)
        self.status = status
