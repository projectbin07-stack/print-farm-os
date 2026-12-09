"""Domain logic. Functions take a SQLAlchemy ``Session`` and raise ``ServiceError`` subclasses."""


class ServiceError(Exception):
    status = 400


class NotFound(ServiceError):
    status = 404


class Conflict(ServiceError):
    status = 409
