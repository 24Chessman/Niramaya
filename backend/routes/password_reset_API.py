import hashlib
import hmac
import logging
import os
import secrets
import smtplib
import threading
import time
from email.mime.text import MIMEText

import bcrypt
from flask import Blueprint, jsonify

from security import allow, connect_db, json_body, rate_limit

# Create Blueprint for password reset routes
password_reset_bp = Blueprint('password_reset', __name__)

OTP_TTL = 600
OTP_MAX_TRIES = 5
# shortcut: in-memory, so codes are lost on restart and need a single process; move to a table if that changes.
otp_store = {}  # email -> [otp_hash, expires_at, tries_left]
otp_lock = threading.Lock()


def generate_otp():
    return f"{secrets.randbelow(1_000_000):06d}"


def _hash_otp(otp):
    return hashlib.sha256(otp.encode()).hexdigest()


def send_otp_email(email, otp):
    user = os.environ.get("GMAIL_USER")
    password = os.environ.get("GMAIL_PASS")
    if not user or not password:
        logging.error("GMAIL_USER / GMAIL_PASS are not set in backend/.env")
        return False
    try:
        msg = MIMEText(f'Your OTP for password reset is: {otp}\nIt is valid for 10 minutes.')
        msg['Subject'] = 'Niramaya Password Reset OTP'
        msg['From'] = user
        msg['To'] = email

        with smtplib.SMTP_SSL('smtp.gmail.com', 465, timeout=20) as server:
            server.login(user, password)
            server.sendmail(user, email, msg.as_string())
        return True
    except Exception:
        logging.exception("could not send OTP email")
        return False


def _account_exists(email):
    conn = connect_db()
    try:
        with conn.cursor() as cursor:
            cursor.execute("SELECT 1 FROM account_tbl WHERE email = %s", (email,))
            return cursor.fetchone() is not None
    finally:
        conn.close()


# Forgot Password API
@password_reset_bp.route('/forgotpassword', methods=['POST'])
@rate_limit(5, 900)
def forgot_password():
    email = json_body().get('email')
    if not isinstance(email, str) or not email:
        return jsonify({"success": False, "message": "Email is required"}), 400

    # Same answer whether or not the account exists
    reply = jsonify({"success": True, "message": "If that email is registered, an OTP has been sent"})
    try:
        if _account_exists(email) and allow(("otp", email), 3, 900):
            otp = generate_otp()
            with otp_lock:
                otp_store[email] = [_hash_otp(otp), time.monotonic() + OTP_TTL, OTP_MAX_TRIES]
            # In the background, so response time does not reveal which emails exist
            threading.Thread(target=send_otp_email, args=(email, otp), daemon=True).start()
    except Exception:
        logging.exception("forgot password failed")
    return reply


def consume_otp(email, otp):
    """True once for the right, unexpired code; each wrong guess uses up a try."""
    with otp_lock:
        entry = otp_store.get(email)
        if not entry:
            return False
        otp_hash, expires_at, tries_left = entry
        if time.monotonic() > expires_at or tries_left <= 0:
            del otp_store[email]
            return False
        if not hmac.compare_digest(otp_hash, _hash_otp(otp)):
            entry[2] -= 1
            return False
        del otp_store[email]
        return True


# Reset Password API
@password_reset_bp.route('/resetpassword', methods=['POST'])
@rate_limit(10, 900)
def reset_password():
    conn = None
    try:
        data = json_body()
        email = data.get('email')
        otp = data.get('otp')
        new_password = data.get('new_password')

        if not all(isinstance(v, str) and v for v in (email, otp, new_password)):
            return jsonify({"success": False, "message": "Email, OTP and new password are required"}), 400

        hashed_password = bcrypt.hashpw(new_password.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')

        if not consume_otp(email, otp):
            return jsonify({"success": False, "message": "Invalid or expired OTP"}), 400

        conn = connect_db()
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE account_tbl SET password_hash = %s WHERE email = %s",
            (hashed_password, email)
        )
        conn.commit()

        return jsonify({"success": True, "message": "Password reset successfully"}), 200

    except Exception:
        logging.exception("password reset failed")
        return jsonify({"success": False, "message": "Server error"}), 500
    finally:
        if conn:
            conn.close()
