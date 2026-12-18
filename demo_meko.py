"""Demo: shared memory backed by Meko (degrades to local stub w/o key).

Offline by default (no network):  python3 demo_meko.py
Live check (health + ensure datapack, Free tier):  python3 demo_meko.py --live

The API key is read from .secrets/meko_api_key or $MEKO_API_KEY and is
never printed.
"""
import sys

from shared_memory import (Agent, BudgetGuard, LocalStubModel,
                           MekoBackedMemory, MekoClient, SharedMemory)


def main() -> None:
    live = "--live" in sys.argv
    mem = SharedMemory(merge_strategy="confidence")
    backed = MekoBackedMemory(mem, MekoClient())
    if live:
        print("meko health:", backed.client.health())
        print("connect mode:", backed.connect())
    else:
        print(f"offline demo; key configured: {backed.client.available} "
              f"(mode would be {backed.mode}; pass --live to call Meko)")

    model = BudgetGuard(LocalStubModel(), token_budget=2000)
    researcher = Agent("researcher", mem, model)
    planner = Agent("planner", mem, model)
    reviewer = Agent("reviewer", mem, model)
    researcher.remember("deadline", "2027-01-18 15:59 Beijing",
                        source="official rules page", confidence=0.95)
    planner.remember("deadline", "2027-01-19", source="memory of a tweet",
                     confidence=0.4)  # conflict -> rejected, provenance kept
    planner.remember("plan", "Meko datapack + local conflict merge",
                     source="planning session", confidence=0.8)
    print("\n== reviewer recalls 'deadline plan' ==")
    print(reviewer.summarize("deadline plan"))
    print("\n== status ==")
    print(backed.status() if live else
          {"mode": backed.mode, "local_keys": len(mem.snapshot())})


if __name__ == "__main__":
    main()
