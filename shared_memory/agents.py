"""Demo agents that cooperate only through the shared memory layer."""
from __future__ import annotations

from .model import BudgetGuard, QuotaExhausted
from .store import SharedMemory


class Agent:
    def __init__(self, name: str, memory: SharedMemory,
                 model: BudgetGuard | None = None) -> None:
        if not isinstance(name, str) or not name.strip():
            raise ValueError("agent name must be a non-empty string")
        if not (callable(getattr(memory, "write", None))
                and callable(getattr(memory, "search", None))):
            raise ValueError("memory must provide write()/search()")
        if model is not None \
                and not callable(getattr(model, "complete", None)):
            raise ValueError("model must provide complete()")
        self.name = name.strip()
        self.memory = memory
        self.model = model

    def remember(self, key: str, value: str, *, source: str,
                 confidence: float = 0.5) -> None:
        self.memory.write(key, value, agent=self.name, source=source,
                          confidence=confidence)

    def recall(self, query: str) -> list[str]:
        # MekoBackedMemory.search takes agent_id (cross-agent semantic
        # recall); plain SharedMemory.search does not.
        try:
            entries = self.memory.search(query, agent_id=self.name)
        except TypeError:
            entries = self.memory.search(query)
        return [f"{e.key} = {e.value} (by {e.agent}, src {e.source}, "
                f"conf {e.confidence})" for e in entries]

    def summarize(self, query: str) -> str:
        facts = self.recall(query)
        if self.model is None:
            return "\n".join(facts)
        try:
            out = self.model.complete("\n".join(facts))
            if not isinstance(out, str):
                raise ValueError("model complete() must return a string")
            return out
        except QuotaExhausted as exc:  # stop, never pay
            return f"[stopped: {exc}]\n" + "\n".join(facts)
