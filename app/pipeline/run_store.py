"""Run state, one local JSON file per run."""

import json
import os
from datetime import datetime, timezone

LOCAL_STORE_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    ".run_store",
)


class LocalJSONRunStore:
    def __init__(self, base_dir: str = LOCAL_STORE_DIR):
        self.base_dir = base_dir
        os.makedirs(self.base_dir, exist_ok=True)

    def _path(self, run_id: str) -> str:
        return os.path.join(self.base_dir, f"{run_id}.json")

    def create_run(self, run_id: str, initial: dict) -> None:
        with open(self._path(run_id), "w") as f:
            json.dump(initial, f, indent=2, default=str)

    def write_field(self, run_id: str, field: str, value) -> None:
        doc = self.read_run(run_id)
        doc[field] = value
        doc["updated_at"] = datetime.now(timezone.utc).isoformat()
        with open(self._path(run_id), "w") as f:
            json.dump(doc, f, indent=2, default=str)

    def read_run(self, run_id: str) -> dict:
        with open(self._path(run_id)) as f:
            return json.load(f)


def get_run_store() -> LocalJSONRunStore:
    return LocalJSONRunStore()
