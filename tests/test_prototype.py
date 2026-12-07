import re
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import app as prototype


class PrototypeTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.database = Path(directory) / "test.db"
        self.enterContext(patch.object(prototype, "DATABASE", self.database))
        self.enterContext(patch.dict(prototype.app.config, TESTING=True))
        prototype.init_db()
        self.client = prototype.app.test_client()

    def rows(self, sql, parameters=()):
        with prototype.app.app_context():
            return prototype.get_db().execute(sql, parameters).fetchall()

    def csrf(self, client, route="/"):
        response = client.get(route, follow_redirects=True)
        return re.search(r'name="csrf_token" value="([^"]+)"', response.text).group(1)

    def login(self, client, email="admin@example.edu", password="AdminDemo!234"):
        return client.post("/", data={
            "csrf_token": self.csrf(client), "email": email, "password": password,
        }, follow_redirects=True)

    def tutor_id(self, email="alex@example.edu"):
        return self.rows("SELECT id FROM users WHERE email = ?", (email,))[0]["id"]

    def assign(self, client, slot, tutor):
        return client.post(f"/slots/{slot}/assign", data={
            "csrf_token": self.csrf(client, "/dashboard"), "tutor_id": tutor,
        }, follow_redirects=True)

    def test_scope_and_admin_dashboard(self):
        tables = self.rows("SELECT name FROM sqlite_master WHERE type = 'table'")
        self.assertEqual({row["name"] for row in tables}, {"users", "tutorial_slots", "allocations"})
        login = self.client.get("/")
        self.assertIn("Sign in", login.text)
        self.assertEqual(login.headers["Cache-Control"], "no-store")
        with self.client.get("/static/styles.css") as stylesheet:
            self.assertEqual(stylesheet.status_code, 200)
        self.assertEqual(self.client.get("/dashboard").location, "/")
        dashboard = self.login(self.client)
        self.assertIn("Coverage overview", dashboard.text)
        self.assertLess(dashboard.text.index("Monday"), dashboard.text.index("Tuesday"))
        self.assertIn("Assign a tutor", self.client.get("/slots/1").text)

    def test_assign_persist_and_remove(self):
        self.login(self.client)
        tutor = self.tutor_id()
        self.assertIn("Tutor assigned successfully.", self.assign(self.client, 1, tutor).text)
        self.assertIn("1 / 1 staffed", self.client.get("/dashboard").text)
        with closing(sqlite3.connect(self.database)) as db:
            saved = db.execute("SELECT tutor_id FROM allocations WHERE slot_id = 1").fetchone()
        self.assertEqual(saved, (tutor,))
        route = f"/slots/1/remove/{tutor}"
        data = {"csrf_token": self.csrf(self.client, "/slots/1")}
        self.assertIn("Tutor removed", self.client.post(route, data=data, follow_redirects=True).text)
        self.assertIn("No matching allocation", self.client.post(route, data=data, follow_redirects=True).text)
        self.assertEqual(self.rows("SELECT id FROM allocations"), [])

    def test_tutor_can_only_read_own_schedule_and_details(self):
        self.login(self.client)
        self.assign(self.client, 1, self.tutor_id())
        self.assign(self.client, 5, self.tutor_id("sam@example.edu"))
        tutor = prototype.app.test_client()
        schedule = self.login(tutor, "alex@example.edu", "TutorDemo!234")
        self.assertIn("My allocations", schedule.text)
        self.assertIn('href="/slots/1"', schedule.text)
        self.assertNotIn("MATH110", schedule.text)
        detail = tutor.get("/slots/1")
        self.assertEqual(detail.status_code, 200)
        self.assertNotIn("ASSIGNED TUTORS", detail.text)
        self.assertNotIn("@example.edu", detail.text)
        self.assertEqual(tutor.get("/slots/5").status_code, 404)
        token = self.csrf(tutor, "/dashboard")
        self.assertEqual(tutor.post("/slots/2/assign", data={"csrf_token": token}).status_code, 403)
        self.assertEqual(tutor.post(f"/slots/1/remove/{self.tutor_id()}", data={
            "csrf_token": token,
        }).status_code, 403)

    def test_capacity_duplicates_and_overlapping_slots(self):
        self.login(self.client)
        tutor = self.tutor_id()
        self.assign(self.client, 1, tutor)
        self.assertIn("already assigned", self.assign(self.client, 1, tutor).text)
        self.assertIn("already fully staffed", self.assign(
            self.client, 1, self.tutor_id("sam@example.edu"),
        ).text)
        self.assertIn("another session at this time", self.assign(self.client, 5, tutor).text)
        self.assertIn("Tutor assigned successfully.", self.assign(self.client, 2, tutor).text)

    def test_concurrent_requests_respect_slot_capacity(self):
        clients = [prototype.app.test_client(), prototype.app.test_client()]
        for client in clients:
            self.login(client)
        tutors = [self.tutor_id(), self.tutor_id("sam@example.edu")]
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(self.assign, client, 1, tutor) for client, tutor in zip(clients, tutors)]
        pages = [future.result().text for future in futures]
        self.assertEqual(sum("Tutor assigned successfully." in page for page in pages), 1)
        self.assertEqual(sum("already fully staffed" in page for page in pages), 1)
        self.assertEqual(len(self.rows("SELECT id FROM allocations")), 1)

    def test_missing_or_non_ascii_form_token_is_rejected(self):
        self.login(self.client)
        for data in ({}, {"csrf_token": "é"}):
            self.assertEqual(self.client.post("/slots/1/assign", data=data).status_code, 400)
        self.assertEqual(self.rows("SELECT id FROM allocations"), [])

    def test_invalid_tutor_and_slot_ids_are_handled(self):
        self.login(self.client)
        for invalid_id in ("invalid", str(2**63), "-1"):
            self.assertIn("Choose a valid tutor", self.assign(self.client, 1, invalid_id).text)
        self.assertEqual(self.client.get(f"/slots/{2**63}").status_code, 404)
        self.assertEqual(self.rows("SELECT id FROM allocations"), [])

    def test_email_with_apostrophe_is_looked_up_as_data(self):
        with prototype.app.app_context():
            db = prototype.get_db()
            with db:
                db.execute("UPDATE users SET email = ? WHERE email = ?", (
                    "o'neil@example.edu", "alex@example.edu",
                ))
        failure = self.login(self.client, "o'neil@example.edu", "wrong")
        self.assertIn("Email or password was not recognised.", failure.text)
        self.assertIn("My allocations", self.login(
            self.client, "o'neil@example.edu", "TutorDemo!234",
        ).text)
        self.assertEqual(self.rows("SELECT COUNT(*) FROM users")[0][0], 4)

    def test_sign_out_ends_access(self):
        self.login(self.client)
        token = self.csrf(self.client, "/dashboard")
        self.assertEqual(self.client.post("/logout", data={"csrf_token": token}).location, "/")
        self.assertEqual(self.client.get("/dashboard").location, "/")

    def test_admin_creates_trainer_who_can_sign_in_and_tutor_cannot_create_one(self):
        self.login(self.client)
        token = self.csrf(self.client, "/dashboard")
        data = {"csrf_token": token, "full_name": "New Trainer", "email": "new@example.edu",
                "password": "password123"}
        response = self.client.post("/trainers", data=data, follow_redirects=True)
        self.assertIn("Trainer account created", response.text)
        self.assertIn("already exists", self.client.post("/trainers", data=data, follow_redirects=True).text)
        trainer = prototype.app.test_client()
        self.assertIn("My allocations", self.login(trainer, "new@example.edu", "password123").text)
        self.assertNotIn("Add a trainer", trainer.get("/dashboard").text)
        data.update(csrf_token=self.csrf(trainer, "/dashboard"), email="other@example.edu")
        self.assertEqual(trainer.post("/trainers", data=data).status_code, 403)
        self.assertEqual(len(self.rows("SELECT id FROM users WHERE email = ?", ("other@example.edu",))), 0)

    def test_both_roles_add_unit_session_but_invalid_data_is_rejected(self):
        trainer = prototype.app.test_client()
        self.login(trainer, "alex@example.edu", "TutorDemo!234")
        data = {"csrf_token": self.csrf(trainer, "/dashboard"), "unit_code": "NEW101",
                "unit_name": "New unit", "day": "Friday", "start_time": "10:00",
                "end_time": "11:00", "room": "B101", "max_tutors": "1"}
        self.assertIn("Unit session added", trainer.post("/units", data=data, follow_redirects=True).text)
        self.login(self.client)
        self.assertIn("NEW101", self.client.get("/dashboard").text)
        data.update(csrf_token=self.csrf(self.client, "/dashboard"), unit_code="NEW102")
        self.assertIn("Unit session added", self.client.post("/units", data=data, follow_redirects=True).text)
        data.update(unit_code="BAD", end_time="09:00")
        self.assertIn("Enter valid", self.client.post("/units", data=data, follow_redirects=True).text)
        self.assertEqual(len(self.rows("SELECT id FROM tutorial_slots WHERE unit_code = ?", ("BAD",))), 0)
