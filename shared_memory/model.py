"""Model-layer abstraction with a hard zero-cost budget guard.

Rule (ContextCon hard condition): runtime model usage must be local or
free-quota only, and must STOP at the quota ceiling -- never fall through
to a paid API. BudgetGuard enforces that: once the token budget is spent
it raises QuotaExhausted instead of calling anything billable.
"""
from __future__ import annotations


class QuotaExhausted(RuntimeError):
    """Raised when the free/local budget is spent. Callers must stop."""


class LocalStubModel:
    """Deterministic local stand-in: extractive summary, no network."""

    name = "local-stub"

    def complete(self, prompt: str, *, max_tokens: int = 128) -> str:
        if not isinstance(prompt, str):
            raise ValueError("prompt must be a string")
        if not isinstance(max_tokens, int) or isinstance(max_tokens, bool) \
                or max_tokens <= 0:
            raise ValueError("max_tokens must be a positive int")
        lines = [ln.strip() for ln in prompt.splitlines() if ln.strip()]
        summary = "; ".join(lines[:3])
        return summary[: max_tokens * 4]


class BudgetGuard:
    """Wraps any model client; counts tokens and hard-stops at ceiling."""

    def __init__(self, model, token_budget: int) -> None:
        if not callable(getattr(model, "complete", None)):
            raise ValueError("model must provide complete()")
        if not isinstance(token_budget, int) \
                or isinstance(token_budget, bool) or token_budget <= 0:
            raise ValueError("token_budget must be positive")
        self.model = model
        self.token_budget = token_budget
        self.used = 0

    @property
    def remaining(self) -> int:
        return self.token_budget - self.used

    def complete(self, prompt: str, *, max_tokens: int = 128) -> str:
        if not isinstance(prompt, str):
            raise ValueError("prompt must be a string")
        if not isinstance(max_tokens, int) or isinstance(max_tokens, bool) \
                or max_tokens <= 0:
            raise ValueError("max_tokens must be a positive int")
        est = max(1, len(prompt) // 4) + max_tokens
        if est > self.remaining:
            raise QuotaExhausted(
                f"free/local budget exhausted: need ~{est}, "
                f"remaining {self.remaining}; stopping instead of paying")
        try:
            out = self.model.complete(prompt, max_tokens=max_tokens)
        except BaseException:
            self.used += est  # call happened (may have billed); charge
            raise
        self.used += est  # the call happened; charge even if unusable
        if not isinstance(out, str):
            raise ValueError("model complete() must return a string")
        # Enforce the cap the budget was charged for: a model that
        # ignores max_tokens must not blow the free/local ceiling
        # (est. 4 chars/token, same heuristic as the charge).
        return out[: max_tokens * 4]
