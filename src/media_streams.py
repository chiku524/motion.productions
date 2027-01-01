"""Shared stream selection rules for verification and synchronized discovery."""


class MultipleStreamsError(ValueError):
    """A player could present a different track from the one being measured."""

    def __init__(self, kind: str, count: int):
        self.count = count
        super().__init__(f"Expected one {kind} stream, found {count}")
