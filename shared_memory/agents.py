"""Demo agents that cooperate only through the shared memory layer."""
from __future__ import annotations

from .model import BudgetGuard, QuotaExhausted
from .store import SharedMemory


class Agent:
    def __init__(self, name: str, memory: SharedMemory,
                 model: BudgetGuard | None = None) -> None:
        self.name = name
        self.memory = memory
        self.model = model

    def remember(self, key: str, value: str, *, source: str,
                 confidence: float = 0.5) -> None:
        self.memory.write(key, value, agent=self.name, source=source,
                          confidence=confidence)

    def recall(self, query: str) -> list[str]:
        return [f"{e.key} = {e.value} (by {e.agent}, src {e.source}, "
                f"conf {e.confidence})" for e in self.memory.search(query)]

    def summarize(self, query: str) -> str:
        facts = self.recall(query)
        if self.model is None:
            return "\n".join(facts)
        try:
            return self.model.complete("\n".join(facts))
        except QuotaExhausted as exc:  # stop, never pay
            return f"[stopped: {exc}]\n" + "\n".join(facts)
