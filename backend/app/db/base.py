"""SQLAlchemy declarative base shared by database models."""

from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass
