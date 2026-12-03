"""Write notify/docs/sample-payload.json by running the real CLI (--dry-run) against the
fake API from the tests (fixture JSON). Then render it:

    python notify/docs/make_sample.py
    node notify/docs/render-card.mjs notify/docs/sample-payload.json notify/docs/card.png
"""

from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent))  # adoption-kit/

from notify.digest import main  # noqa: E402
from notify.tests.conftest import FakeApi  # noqa: E402

if __name__ == "__main__":
    out = HERE / "sample-payload.json"
    with FakeApi() as api:
        rc = main(["--dry-run", "--api-base", api.base, "--dashboard-url", "https://adoption.example.com/",
                   "--out", str(out)])
    print(f"wrote {out} (exit {rc})", file=sys.stderr)
    sys.exit(rc)
