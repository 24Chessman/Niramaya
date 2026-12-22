"""Security checks. Run: python test_security.py (needs no Postgres, no AI models, sends no email)."""
import datetime
import os
import sqlite3
import sys
import tempfile
import types
import unittest
from unittest import mock

os.environ["SECRET_KEY"] = "test-only-" + "x" * 40

# Stand-ins for the heavy AI libraries, so nothing is downloaded or called
transformers = types.ModuleType("transformers")
transformers.pipeline = lambda *a, **k: None
transformers.BioGptTokenizer = transformers.BioGptForCausalLM = mock.MagicMock()
sys.modules["transformers"] = transformers
sys.modules["google.generativeai"] = mock.MagicMock()

import security

DB = os.path.join(tempfile.mkdtemp(), "test.db")
sqlite3.register_converter("TIMESTAMP", lambda v: datetime.datetime.fromisoformat(v.decode()))


class Cursor:
    """Runs the app's real SQL against SQLite."""
    def __init__(self, cursor):
        self.c = cursor

    def execute(self, sql, params=()):
        self.c.execute(sql.replace("%s", "?"), params)

    def __getattr__(self, name):
        return getattr(self.c, name)

    def close(self):  # psycopg2 allows closing twice, sqlite3 does not
        try:
            self.c.close()
        except sqlite3.ProgrammingError:
            pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class Conn:
    def __init__(self):
        self.db = sqlite3.connect(DB, detect_types=sqlite3.PARSE_DECLTYPES)

    def cursor(self):
        return Cursor(self.db.cursor())

    def commit(self):
        self.db.commit()

    def close(self):
        self.db.close()


security.connect_db = Conn  # before the routes import it

import app as application
from routes import password_reset_API as reset


class SecurityTest(unittest.TestCase):
    def setUp(self):
        db = sqlite3.connect(DB)
        db.executescript("""
            DROP TABLE IF EXISTS account_tbl; DROP TABLE IF EXISTS member_tbl; DROP TABLE IF EXISTS chat_history_tbl;
            CREATE TABLE account_tbl (account_id INTEGER PRIMARY KEY, email TEXT UNIQUE, password_hash TEXT, family_name TEXT);
            CREATE TABLE member_tbl (member_id INTEGER PRIMARY KEY, account_id INT, name TEXT, gender TEXT, age INT, height INT, weight INT);
            CREATE TABLE chat_history_tbl (history_id INTEGER PRIMARY KEY, account_id INT, member_id INT, user_input TEXT,
                bot_response TEXT, model TEXT, timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP);
        """)
        db.close()
        security._hits.clear()
        reset.otp_store.clear()
        self.client = application.app.test_client()

    def post(self, path, body=None, token=None):
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        return self.client.post(path, json=body or {}, headers=headers)

    def account(self, email):
        r = self.post("/register", {"fname": "F", "email": email, "password": "pw-12345"})
        return r.get_json()["token"]

    def member(self, token):
        body = {"name": "M", "gender": "f", "age": 30, "height": 160, "weight": 60}
        return self.post("/addmember", body, token).get_json()["member_id"]

    def test_data_routes_need_a_valid_token(self):
        for path in ("/addmember", "/getuser", "/updatemember", "/removeuser", "/getmembers",
                     "/savechat", "/getchat", "/deletechat"):
            self.assertEqual(self.post(path, {"account_id": 1}).status_code, 401, path)
            self.assertEqual(self.post(path, {"account_id": 1}, "forged").status_code, 401, path)

    def test_one_account_cannot_touch_another(self):
        alice, bob = self.account("a@x.test"), self.account("b@x.test")
        member = self.member(alice)
        chat = {"member_id": member, "user_input": "q", "bot_response": "a", "model": "Gemini"}
        history = self.post("/savechat", chat, alice).get_json()["history_id"]
        ids = {"account_id": 1, "member_id": member, "history_id": history}
        change = {**ids, "name": "x", "gender": "f", "age": 1, "height": 1, "weight": 1}

        self.assertEqual(self.post("/getmembers", ids, bob).get_json()["members"], [])
        self.assertFalse(self.post("/getuser", ids, bob).get_json()["success"])
        self.assertEqual(self.post("/updatemember", change, bob).status_code, 404)
        self.assertFalse(self.post("/removeuser", ids, bob).get_json()["success"])
        self.assertEqual(self.post("/savechat", chat, bob).status_code, 404)
        self.assertEqual(self.post("/getchat", ids, bob).get_json()["history"], [])
        self.assertEqual(self.post("/deletechat", ids, bob).status_code, 404)

        self.assertEqual(self.post("/getuser", ids, alice).get_json()["name"], "M")
        self.assertEqual(len(self.post("/getchat", ids, alice).get_json()["history"]), 1)

    def request_otp(self, email):
        with mock.patch.object(reset, "send_otp_email") as send, \
             mock.patch.object(reset.threading, "Thread") as thread:
            thread.side_effect = lambda target, args, daemon: mock.Mock(start=lambda: target(*args))
            r = self.post("/forgotpassword", {"email": email})
        return r.get_json(), (send.call_args.args[1] if send.called else None)

    def reset(self, email, otp):
        return self.post("/resetpassword", {"email": email, "otp": otp, "new_password": "new-pw-1"})

    def test_password_reset_needs_the_emailed_otp(self):
        old_token = self.account("a@x.test")
        reply, otp = self.request_otp("a@x.test")
        self.assertEqual(reply, self.request_otp("nobody@x.test")[0])
        self.assertEqual(set(reply), {"success", "message"})
        otp = self.request_otp("a@x.test")[1]
        wrong = "000000" if otp != "000000" else "111111"

        self.assertEqual(self.post("/resetpassword", {"account_id": 1, "new_password": "x"}).status_code, 400)
        self.assertEqual(self.reset("a@x.test", wrong).status_code, 400)
        self.assertEqual(self.reset("a@x.test", otp).status_code, 200)
        self.assertEqual(self.reset("a@x.test", otp).status_code, 400)  # single use
        self.assertEqual(self.post("/getmembers", token=old_token).status_code, 401)
        self.assertTrue(self.post("/userlogin", {"email": "a@x.test", "password": "new-pw-1"}).get_json()["success"])

    def test_otp_expires_and_locks_after_wrong_guesses(self):
        self.account("a@x.test")
        otp = self.request_otp("a@x.test")[1]
        reset.otp_store["a@x.test"][1] = 0
        self.assertFalse(reset.consume_otp("a@x.test", otp))
        otp = self.request_otp("a@x.test")[1]
        for _ in range(reset.OTP_MAX_TRIES):
            self.assertFalse(reset.consume_otp("a@x.test", "wrong"))
        self.assertFalse(reset.consume_otp("a@x.test", otp))

    def test_login_is_rate_limited_and_vague(self):
        self.account("a@x.test")
        unknown = self.post("/userlogin", {"email": "no@x.test", "password": "p"}).get_json()
        wrong = self.post("/userlogin", {"email": "a@x.test", "password": "p"}).get_json()
        self.assertEqual(unknown, wrong)
        codes = [self.post("/userlogin", {"email": "a@x.test", "password": "p"}).status_code for _ in range(10)]
        self.assertEqual(codes[-1], 429)

    def test_cors_and_symptom_model(self):
        r = self.client.post("/asklrv2", json={"symptoms": "itching skin_rash"},
                             headers={"Origin": "https://evil.example"})
        self.assertNotIn("Access-Control-Allow-Origin", r.headers)
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.get_json()["predicted_disease"])
        self.assertEqual(self.client.get("/question_input.html").status_code, 200)
        self.assertEqual(self.client.get("/../backend/.env").status_code, 404)


if __name__ == "__main__":
    unittest.main()
