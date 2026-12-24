"""Errors the API turns into responses. See foundry/api/main.py."""


class ServingError(Exception):
    status = 500


class NotFound(ServingError):
    """The model does not exist or has no production version."""

    status = 404


class BadRows(ServingError):
    """The rows do not fit the model."""

    status = 422


class Unavailable(ServingError):
    """The production version cannot be loaded, and there is no older one to use."""

    status = 503
