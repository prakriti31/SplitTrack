"""Seed script: 100 people, 10 groups, ~40 split expenses for a demo user.

Usage (inside docker compose network, against the running gateway):

    docker compose exec api-gateway python -c "import scripts.seed_demo"

Or, from the host (the default):

    python scripts/seed_demo.py \\
        --base http://localhost:8000 \\
        --email demo@tracksplitai.com \\
        --password supersecret123

The script is idempotent-ish: re-running signs the user in if signup 409s, and
skips a seed cycle if the user already has >= 90 people.
"""
from __future__ import annotations

import argparse
import json
import random
import sys
import time
import urllib.request
import urllib.error
from datetime import datetime, timedelta

FIRST_NAMES = [
    "Aarav", "Aanya", "Ada", "Aditi", "Ahmed", "Aiden", "Aisha", "Alex", "Alice", "Amara",
    "Amelia", "Amit", "Ana", "Andre", "Anika", "Arjun", "Asha", "Ava", "Ayaan", "Beatrice",
    "Ben", "Bianca", "Carlos", "Carmen", "Chen", "Chloe", "Dante", "Dev", "Dhruv", "Elena",
    "Eli", "Emma", "Esha", "Fatima", "Felix", "Freya", "Gabriel", "Giulia", "Hana", "Hassan",
    "Hiro", "Ibrahim", "Ines", "Isabella", "Ishaan", "Jacob", "Jade", "Jia", "Jin", "Julian",
    "Kavya", "Kenji", "Kiran", "Lara", "Leila", "Leo", "Liam", "Lily", "Lucas", "Maya",
    "Mateo", "Meera", "Mia", "Mikhail", "Mina", "Naomi", "Nia", "Nikhil", "Noah", "Omar",
    "Oscar", "Priya", "Rahul", "Raj", "Rania", "Rhea", "Rohan", "Sami", "Sana", "Sara",
    "Selin", "Shreya", "Sofia", "Sora", "Suhas", "Tanvi", "Tariq", "Theo", "Uma", "Valentina",
    "Vikram", "Vivaan", "Wei", "Yara", "Yusuf", "Zain", "Zara", "Zion", "Lena", "Kira",
]

LAST_NAMES = [
    "Ahmed", "Andersson", "Bianchi", "Chen", "Cohen", "da Silva", "Devi", "Dimitrov", "Ferrari",
    "Fischer", "Garcia", "Gupta", "Hassan", "Hernandez", "Iyer", "Johansson", "Kapoor", "Khan",
    "Kim", "Kowalski", "Kumar", "Li", "Lopez", "Mehta", "Miller", "Nakamura", "Nguyen", "Novak",
    "O'Connor", "Okafor", "Patel", "Park", "Petrov", "Pereira", "Rao", "Reddy", "Rivera",
    "Rossi", "Sato", "Schneider", "Sharma", "Singh", "Smith", "Suzuki", "Tanaka", "Thakur",
    "Tran", "Vasquez", "Wang", "Yamamoto", "Zhang",
]

GROUP_IDEAS = [
    ("Roommates", "home", "Monthly rent, utilities, and shared groceries"),
    ("Weekend Trip - Big Sur", "trip", "Gas, AirBnB, and food for the trip"),
    ("Office Lunches", "food", "Tuesday + Thursday office lunch rotation"),
    ("Ski Club", "outdoors", "Lift tickets, gear rentals, lodge"),
    ("Birthday Squad", "gift", "Shared birthday gifts and dinners"),
    ("Book Club", "book", "Monthly books, snacks, and wine"),
    ("Gym Buddies", "gym", "Membership + supplement splits"),
    ("Euro Trip 2026", "trip", "Flights, hotels, and activities"),
    ("Poker Night", "party", "Chips, drinks, snacks"),
    ("Kitchen Experiments", "food", "Shared ingredients and new cookware"),
]

SAMPLE_EXPENSES = [
    ("Starbucks", "Team coffee run", 42.50, "Food & Dining"),
    ("Whole Foods", "Weekly groceries", 187.30, "Groceries"),
    ("Uber", "Airport ride", 64.80, "Transportation"),
    ("Pacific Gas & Electric", "Utility bill", 120.40, "Utilities"),
    ("Netflix", "Monthly subscription", 22.99, "Subscriptions"),
    ("Spotify Family", "Monthly subscription", 16.99, "Subscriptions"),
    ("Chipotle", "Lunch run", 78.25, "Food & Dining"),
    ("Amazon", "Cleaning supplies", 54.10, "Shopping"),
    ("Trader Joe's", "Party snacks", 65.40, "Groceries"),
    ("Costco", "Monthly bulk run", 412.60, "Groceries"),
    ("AirBnB", "Big Sur weekend", 520.00, "Travel"),
    ("Shell Gas", "Road trip fuel", 92.30, "Transportation"),
    ("Blue Bottle", "Morning coffee", 14.75, "Food & Dining"),
    ("Olive Garden", "Team dinner", 186.40, "Food & Dining"),
    ("Nike", "Running shoes", 145.00, "Shopping"),
    ("Target", "Household restock", 89.60, "Shopping"),
    ("Sweetgreen", "Salad Wednesday", 68.80, "Food & Dining"),
    ("REI", "Camping gear", 232.45, "Shopping"),
    ("In-N-Out", "Late-night burger", 34.20, "Food & Dining"),
    ("Doordash", "Sushi night", 72.60, "Food & Dining"),
    ("Comcast", "Internet bill", 85.00, "Utilities"),
    ("LA Fitness", "Monthly membership", 39.99, "Health & Fitness"),
    ("Apple", "iCloud storage", 9.99, "Subscriptions"),
    ("Kaiser Permanente", "Co-pay", 45.00, "Health & Fitness"),
    ("Safeway", "Grocery pickup", 138.75, "Groceries"),
]


def _http(method: str, url: str, token: str | None = None, body: dict | None = None) -> tuple[int, dict]:
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            payload = r.read().decode() or "{}"
            return r.status, json.loads(payload) if payload else {}
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode() or "{}")


def _ensure_user(base: str, email: str, password: str) -> str:
    status_code, body = _http("POST", f"{base}/api/auth/signup", body={"email": email, "password": password})
    if status_code == 409:
        status_code, body = _http("POST", f"{base}/api/auth/login", body={"email": email, "password": password})
    if status_code >= 400:
        raise SystemExit(f"auth failed: {status_code} {body}")
    return body["access_token"]


def seed(base: str, email: str, password: str, *, people_target: int = 100, groups_target: int = 10, expenses_target: int = 40) -> None:
    token = _ensure_user(base, email, password)
    print(f"-> auth ok as {email}")

    _, existing_people = _http("GET", f"{base}/api/people?limit=500", token=token)
    if isinstance(existing_people, list) and len(existing_people) >= people_target - 10:
        print(f"already has {len(existing_people)} people — skipping seed (delete via UI to re-seed)")
        return
    existing_names = {p["name"] for p in existing_people} if isinstance(existing_people, list) else set()

    # People
    created_people: list[dict] = []
    attempts = 0
    while len(created_people) < people_target and attempts < people_target * 3:
        attempts += 1
        name = f"{random.choice(FIRST_NAMES)} {random.choice(LAST_NAMES)}"
        if name in existing_names:
            continue
        existing_names.add(name)
        pseudo_email = name.lower().replace(" ", ".").replace("'", "") + "@example.com"
        code, person = _http(
            "POST",
            f"{base}/api/people",
            token=token,
            body={"name": name, "email": pseudo_email},
        )
        if code < 400:
            created_people.append(person)
    print(f"-> created {len(created_people)} people")

    # Groups
    created_groups: list[dict] = []
    for (gname, icon, desc) in GROUP_IDEAS[:groups_target]:
        members = random.sample(created_people, k=min(random.randint(3, 8), len(created_people)))
        code, grp = _http(
            "POST",
            f"{base}/api/groups",
            token=token,
            body={
                "name": gname,
                "icon": icon,
                "description": desc,
                "member_ids": [m["person_id"] for m in members],
            },
        )
        if code < 400:
            created_groups.append(grp)
    print(f"-> created {len(created_groups)} groups")

    # Split expenses
    created_expenses = 0
    for _ in range(expenses_target):
        merchant, desc, amount, _cat = random.choice(SAMPLE_EXPENSES)
        jitter = round(random.uniform(0.8, 1.25), 2)
        amt = round(amount * jitter, 2)
        group = random.choice(created_groups) if created_groups and random.random() < 0.6 else None
        if group and group["member_ids"]:
            participants = ["self"] + random.sample(
                group["member_ids"], k=min(random.randint(2, 4), len(group["member_ids"]))
            )
            group_id = group["group_id"]
        else:
            # random friends, no group
            friends = random.sample(created_people, k=random.randint(1, 3))
            participants = ["self"] + [f["person_id"] for f in friends]
            group_id = None
        paid_by = "self" if random.random() < 0.55 else random.choice(participants[1:])
        code, _ = _http(
            "POST",
            f"{base}/api/expenses",
            token=token,
            body={
                "amount": amt,
                "merchant": merchant,
                "description": desc,
                "paid_by": paid_by,
                "split_type": "equal",
                "participants": participants,
                "group_id": group_id,
            },
        )
        if code < 400:
            created_expenses += 1
        # Be polite to Gemini quota
        time.sleep(0.05)
    print(f"-> created {created_expenses} split expenses")

    # A handful of settlements
    settled = 0
    for _ in range(6):
        friend = random.choice(created_people)
        code, _ = _http(
            "POST",
            f"{base}/api/expenses/settle",
            token=token,
            body={
                "person_id": friend["person_id"],
                "amount": round(random.uniform(5, 80), 2),
                "direction": random.choice(["they_paid_me", "i_paid_them"]),
                "note": f"Settle-up with {friend['name']}",
            },
        )
        if code < 400:
            settled += 1
    print(f"-> recorded {settled} settlements")
    print("done.")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--base", default="http://localhost:8000")
    p.add_argument("--email", default="demo@tracksplitai.com")
    p.add_argument("--password", default="supersecret123")
    p.add_argument("--people", type=int, default=100)
    p.add_argument("--groups", type=int, default=10)
    p.add_argument("--expenses", type=int, default=40)
    args = p.parse_args()
    seed(args.base, args.email, args.password, people_target=args.people, groups_target=args.groups, expenses_target=args.expenses)


if __name__ == "__main__":
    main()
