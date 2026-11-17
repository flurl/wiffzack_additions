from typing import Any, NamedTuple, TypeAlias

DBResult: TypeAlias = list[tuple[Any, ...]] | None


class Article(NamedTuple):
    id: int
    name: str


class StorageModifier(NamedTuple):
    article: Article
    storage_id: int
    amount: int


class AddressValues(NamedTuple):
    """The adressen_basis fields maintained by the address sync (None/NULL is read as "")."""
    firma: str
    vorname: str
    nachname: str
    strasse: str
    plz: str
    ort: str


class WriteResult(NamedTuple):
    # rendered statements that were executed (or, in dry-run mode, would have been)
    statements: list[str]
    executed: bool
    # adresse_id of an inserted record (None in dry-run mode)
    new_id: int | None = None
