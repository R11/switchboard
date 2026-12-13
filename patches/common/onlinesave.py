"""The online disc's own save (notes/design.md, Online saves): its BUP name in place of the retail one, and the bytes of
the game's own default save image that make it start unlocked. Used by the patches' mk*.py."""


def rename(blob, off, retail, online):
    """The NUL-terminated save name at off: retail becomes online (no longer, so the bytes after it stay)."""
    if not 0 < len(online) <= len(retail) or len(retail) > 11:
        raise SystemExit("an online save name is 1-%d characters: %r" % (len(retail), online))
    if bytes(blob[off:off + len(retail) + 1]) != retail + b"\0":
        raise SystemExit("the save name at %X is not %r" % (off, retail))
    blob[off:off + len(retail)] = online.ljust(len(retail), b"\0")


def poke(blob, edits):
    """edits: (offset, stock bytes, new bytes) each; every stock value is checked before any is written."""
    for off, stock, new in edits:
        if len(stock) != len(new) or bytes(blob[off:off + len(stock)]) != stock:
            raise SystemExit("bytes at %X are not %s" % (off, stock.hex()))
    for off, _, new in edits:
        blob[off:off + len(new)] = new
