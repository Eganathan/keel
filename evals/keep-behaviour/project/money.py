"""Prices are whole cents."""


def format_price(cents):
    return f"{cents / 100:.2f}"
