"""The lines a customer reads."""

from money import format_price


def line(name, cents):
    return f"{name}: {format_price(cents)}"
