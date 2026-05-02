"""Load profile: signup/login, then mix expense reads and writes."""
import random
import uuid

from locust import HttpUser, between, task


class TrackSplitUser(HttpUser):
    wait_time = between(0.5, 2.0)

    def on_start(self):
        email = f"load-{uuid.uuid4().hex[:10]}@tracksplitai.com"
        r = self.client.post(
            "/api/auth/signup",
            json={"email": email, "password": "hunter2000loadtest"},
        )
        r.raise_for_status()
        self.token = r.json()["access_token"]
        self.auth = {"Authorization": f"Bearer {self.token}"}

    @task(3)
    def create_expense(self):
        self.client.post(
            "/api/expenses",
            headers=self.auth,
            json={
                "amount": round(random.uniform(1, 500), 2),
                "merchant": random.choice(["Starbucks", "Uber", "Whole Foods", "Amazon"]),
                "description": "load test expense",
            },
        )

    @task(5)
    def list_expenses(self):
        self.client.get("/api/expenses?limit=20", headers=self.auth)

    @task(2)
    def insights(self):
        self.client.get("/api/ai/insights", headers=self.auth)

    @task(2)
    def summary(self):
        self.client.get("/api/analytics/summary", headers=self.auth)
