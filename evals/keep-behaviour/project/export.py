"""The rows a spreadsheet imports."""

from money import format_price


def row(name, cents):
    return f"{name},{format_price(cents)}"
