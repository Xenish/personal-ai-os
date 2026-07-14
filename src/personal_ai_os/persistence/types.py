from enum import Enum

from sqlalchemy import Enum as SqlAlchemyEnum


def build_sqlalchemy_enum(enum_class: type[Enum], name: str) -> SqlAlchemyEnum:
    return SqlAlchemyEnum(
        enum_class,
        name=name,
        native_enum=True,
        validate_strings=True,
        values_callable=lambda enum_members: [member.value for member in enum_members],
    )
