from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any


class FirstVaultClient:
    """HTTP boundary for future Skytree -> FirstVault communication."""

    def __init__(self, base_url: str = "http://127.0.0.1:8877") -> None:
        self.base_url = base_url.rstrip("/")

    def summary(self) -> dict[str, Any]:
        return self.get("/api/firstvault/summary")

    def search(self, query: str, object_type: str = "", limit: int = 25) -> list[dict[str, Any]]:
        params = {"q": query, "limit": str(limit)}
        if object_type:
            params["type"] = object_type
        return self.get("/api/firstvault/search", params)

    def create_entity(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self.post("/api/firstvault/entities", payload)

    def create_document(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self.post("/api/firstvault/documents", payload)

    def create_observation(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self.post("/api/firstvault/observations", payload)

    def create_evidence(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self.post("/api/firstvault/evidence", payload)

    def create_relationship(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self.post("/api/firstvault/relationships", payload)

    def upsert_entity(self, entity_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        payload = {"entity_id": entity_id, **payload}
        return self.upsert("/api/firstvault/entities", entity_id, payload)

    def upsert_document(self, document_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        payload = {"document_id": document_id, **payload}
        return self.upsert("/api/firstvault/documents", document_id, payload)

    def upsert_observation(self, observation_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        payload = {"observation_id": observation_id, **payload}
        return self.upsert("/api/firstvault/observations", observation_id, payload)

    def upsert_evidence(self, evidence_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        payload = {"evidence_id": evidence_id, **payload}
        return self.upsert("/api/firstvault/evidence", evidence_id, payload)

    def upsert_relationship(self, relationship_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        payload = {"relationship_id": relationship_id, **payload}
        return self.upsert("/api/firstvault/relationships", relationship_id, payload)

    def upsert(self, collection_path: str, object_id: str, payload: dict[str, Any]) -> Any:
        existing = self.get(f"{collection_path}/{urllib.parse.quote(object_id, safe='')}")
        if isinstance(existing, dict) and existing.get("error") == "not found":
            return self.post(collection_path, payload)
        return self.put(f"{collection_path}/{urllib.parse.quote(object_id, safe='')}", payload)

    def get(self, path: str, params: dict[str, str] | None = None) -> Any:
        query = f"?{urllib.parse.urlencode(params)}" if params else ""
        try:
            with urllib.request.urlopen(f"{self.base_url}{path}{query}", timeout=10) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return {"error": "not found"}
            raise

    def post(self, path: str, payload: dict[str, Any]) -> Any:
        request = urllib.request.Request(
            f"{self.base_url}{path}",
            data=json.dumps(payload).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=10) as response:
            return json.loads(response.read().decode("utf-8"))

    def put(self, path: str, payload: dict[str, Any]) -> Any:
        request = urllib.request.Request(
            f"{self.base_url}{path}",
            data=json.dumps(payload).encode("utf-8"),
            method="PUT",
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=10) as response:
            return json.loads(response.read().decode("utf-8"))
