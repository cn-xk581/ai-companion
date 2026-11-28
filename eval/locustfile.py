"""Locust 压测：只打不触发 LLM 的读接口，测应用层吞吐。"""
import uuid

from locust import HttpUser, between, task


class AppUser(HttpUser):
    wait_time = between(0.05, 0.25)

    def on_start(self):
        name = f"lt{uuid.uuid4().hex[:10]}"
        resp = self.client.post(
            "/api/v1/auth/register",
            json={"username": name, "password": "secret123"},
            name="/auth/register",
        )
        resp.raise_for_status()
        self.token = resp.json()["access_token"]
        self.headers = {"Authorization": f"Bearer {self.token}"}
        created = self.client.post("/api/v1/sessions", json={}, headers=self.headers, name="/sessions")
        created.raise_for_status()
        self.session_id = created.json()["session_id"]

    @task(6)
    def health(self):
        self.client.get("/api/v1/health", name="/health")

    @task(3)
    def list_sessions(self):
        self.client.get("/api/v1/sessions", headers=self.headers, name="/sessions")

    @task(2)
    def session_detail(self):
        self.client.get(
            f"/api/v1/sessions/{self.session_id}", headers=self.headers, name="/sessions/{id}"
        )

    @task(1)
    def history(self):
        self.client.get(
            f"/api/v1/sessions/{self.session_id}/history",
            headers=self.headers,
            name="/sessions/{id}/history",
        )
