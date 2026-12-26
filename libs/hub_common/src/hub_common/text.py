"""Text from partners, made safe for the database."""


def storable(text: str) -> str:
    """Text that PostgreSQL accepts: no zero bytes, and no broken characters."""
    return text.encode("utf-8", "surrogateescape").decode("utf-8", "replace").replace("\x00", "")
