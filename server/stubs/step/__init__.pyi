# Type stub for step-template (ships without type information), covering the public API.
from collections.abc import Callable, Iterable, Mapping
from typing import IO, Any

class Template:
    template: str
    options: dict[str, Any]

    def __init__(
        self,
        template: str,
        strip: bool = True,
        escape: bool = False,
        postprocess: Callable[[str], str] | Iterable[Callable[[str], str]] | None = None,
    ) -> None: ...
    def expand(self, namespace: Mapping[str, Any] | None = None, **kw: Any) -> str: ...
    def stream(
        self,
        buffer: IO[bytes] | IO[str],
        namespace: Mapping[str, Any] | None = None,
        encoding: str | None = "utf-8",
        buffer_size: int = 65536,
        **kw: Any,
    ) -> None: ...
