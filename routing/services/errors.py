class PlannerError(Exception):
    """Base error; status is the HTTP status the API returns for it."""

    status = 400

    def __init__(self, message, status=None):
        super().__init__(message)
        self.message = message
        if status is not None:
            self.status = status


class InvalidLocation(PlannerError):
    status = 400


class UpstreamError(PlannerError):
    status = 502


class NoFeasiblePlan(PlannerError):
    status = 422
