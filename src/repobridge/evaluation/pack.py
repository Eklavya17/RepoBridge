"""The output of every context builder: an ordered list of items under a token budget."""

from dataclasses import asdict, dataclass, field

FILE_PREFIX = "file:"


@dataclass(frozen=True)
class PackItem:
    """One piece of context.

    ``ref`` is a qualified name for an entity, or ``file:<repo-relative path>`` for a whole file.
    ``fidelity`` is ``full``, ``slice`` or ``signature``. Only ``full`` and ``slice`` count as the
    entity having been *seen* when scoring.
    """

    ref: str
    text: str
    tokens: int
    fidelity: str = "full"

    @property
    def is_file(self) -> bool:
        return self.ref.startswith(FILE_PREFIX)

    @property
    def path(self) -> str:
        return self.ref[len(FILE_PREFIX) :]


@dataclass
class Pack:
    run: str
    budget: int
    items: list[PackItem] = field(default_factory=list)
    excluded: list[str] = field(default_factory=list)
    unresolved: list[str] = field(default_factory=list)

    @property
    def tokens_used(self) -> int:
        return sum(i.tokens for i in self.items)

    def fits(self, tokens: int) -> bool:
        return self.tokens_used + tokens <= self.budget

    def add(self, item: PackItem) -> bool:
        """Append ``item`` if it fits the budget; otherwise record it as excluded."""
        if self.fits(item.tokens):
            self.items.append(item)
            return True
        self.excluded.append(item.ref)
        return False

    def render(self) -> str:
        return "\n\n".join(f"# {i.ref} [{i.fidelity}]\n{i.text}" for i in self.items)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["tokens_used"] = self.tokens_used
        for item in d["items"]:
            item.pop("text")
        return d
