"""CCE application models and report processing."""

from .models import db


def create_app(config=None):
    from app import create_app as factory

    return factory(config)


__all__ = ["create_app", "db"]
