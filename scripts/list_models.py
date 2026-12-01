"""List the OpenAI model ids your API key can use (key from .env), and check the study models.

The study's three models are in src/pricing.py (STUDY_MODELS): gpt-5-nano,
gpt-6-luna and gpt-6.1-terra. After the list, each one is marked OK (your key
can use it; a dated id such as gpt-5-nano-2025-08-07 counts) or NOT AVAILABLE
(enable it for your project on the OpenAI dashboard, Project -> Limits).

Usage: python scripts/list_models.py [filter]     e.g.  python scripts/list_models.py nano
Never prints the key.
"""
import sys

import _common  # noqa: F401

from src.llm import list_models
from src.pricing import STUDY_MODELS, short_name


def study_check(ids: list[str]) -> dict[str, bool]:
    """{study model: True if the key lists it (exact or dated id)}."""
    have = {short_name(m) for m in ids}
    return {m: m in have for m in STUDY_MODELS}


if __name__ == "__main__":
    word = sys.argv[1].lower() if len(sys.argv) > 1 else ""
    all_ids = list_models()
    ids = [m for m in all_ids if word in m.lower()]
    print("\n".join(ids) if ids else "no models matched")
    print(f"\n{len(ids)} model(s)")
    print("\nStudy models (src/pricing.py):")
    for m, ok in study_check(all_ids).items():
        print(f"  {m:<16} {'OK' if ok else 'NOT AVAILABLE for this key'}")
