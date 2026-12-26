"""CCE application models and report processing.

CCE 애플리케이션 모델과 보고서 처리 로직."""

from .models import db


def create_app(config=None):
    from app import create_app as factory

    return factory(config)


__all__ = ["create_app", "db"]
