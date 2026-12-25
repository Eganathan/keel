"""Cut a list into pages."""


def page(items, number, size):
    """The items on page `number`; the first page is 1."""
    start = number * size
    return items[start : start + size]
