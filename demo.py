"""Demo: three agents share one memory; a conflict is merged with provenance.

Run:  python3 demo.py           # human-readable demo
      python3 demo.py --trace   # decision-trace JSONL (why we believe it)
"""
import argparse
import json

from shared_memory import Agent, BudgetGuard, LocalStubModel, SharedMemory


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--trace", action="store_true",
                    help="print decision-trace JSONL and exit")
    args = ap.parse_args()
    mem = SharedMemory(merge_strategy="confidence")
    model = BudgetGuard(LocalStubModel(), token_budget=2000)
    researcher = Agent("researcher", mem, model)
    planner = Agent("planner", mem, model)
    reviewer = Agent("reviewer", mem, model)

    researcher.remember("deadline", "2027-01-18 15:59 Beijing",
                        source="official rules page", confidence=0.95)
    planner.remember("deadline", "2027-01-19", source="memory of a tweet",
                     confidence=0.4)  # conflict -> lower confidence loses
    planner.remember("plan", "ship shared-memory prototype first",
                     source="planning session", confidence=0.8)
    reviewer.remember("budget_rule", "local/free model only, stop at quota",
                      source="team policy", confidence=1.0)

    if args.trace:
        for record in mem.decision_trace():
            print(json.dumps(record, ensure_ascii=False))
        return
    print("== shared snapshot ==")
    for k, v in mem.snapshot().items():
        print(f"  {k} = {v}")
    print("\n== conflicts ==")
    for c in mem.conflicts():
        print(f"  {c.key}: {c.resolution} ({c.reason})")
    print("\n== provenance: deadline ==")
    for e in mem.provenance("deadline"):
        print(f"  v{e.version} {e.value!r} by {e.agent} src={e.source} "
              f"conf={e.confidence}")
    print("\n== reviewer recalls 'deadline budget' ==")
    print(reviewer.summarize("deadline budget"))
    print(f"\nmodel tokens used: {model.used}/{model.token_budget}")


if __name__ == "__main__":
    main()
