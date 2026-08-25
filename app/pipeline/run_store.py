"""Shared pipeline run state, one document per run, one field per agent's
output as it completes, per CLAUDE.md's Firestore model.

Firestore itself is blocked on the GCP hackathon credit, so this module
follows the same pattern already used for app/sandbox/executor.py: a
clean interface (RunStore) with a working local stand-in
(LocalJSONRunStore) so the orchestrator can be built and tested now, and
FirestoreRunStore as the swap-in once GCP is unblocked. get_run_store()
is the only thing callers need, it picks the implementation from
RUN_STORE_BACKEND (defaults to local).
"""

import json
import os
from abc import ABC, abstractmethod
from datetime import datetime, timezone

LOCAL_STORE_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    ".run_store",
)


class RunStore(ABC):
    @abstractmethod
    def create_run(self, run_id: str, initial: dict) -> None: ...

    @abstractmethod
    def write_field(self, run_id: str, field: str, value) -> None: ...

    @abstractmethod
    def read_run(self, run_id: str) -> dict: ...


class LocalJSONRunStore(RunStore):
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


class FirestoreRunStore(RunStore):
    """Matches app/main.py's existing pipeline_runs collection. Untested
    until the GCP hackathon credit lands and a real Firestore database
    exists, this is the swap-in for LocalJSONRunStore, not new design."""

    def __init__(self, project: str | None = None):
        from google.cloud import firestore

        self._db = firestore.Client(project=project or os.environ.get("GOOGLE_CLOUD_PROJECT"))
        self._collection = self._db.collection("pipeline_runs")

    def create_run(self, run_id: str, initial: dict) -> None:
        self._collection.document(run_id).set(initial)

    def write_field(self, run_id: str, field: str, value) -> None:
        self._collection.document(run_id).update({
            field: value,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        })

    def read_run(self, run_id: str) -> dict:
        doc = self._collection.document(run_id).get()
        return doc.to_dict()


def get_run_store() -> RunStore:
    backend = os.environ.get("RUN_STORE_BACKEND", "local")
    if backend == "firestore":
        return FirestoreRunStore()
    return LocalJSONRunStore()
