import logging

import bcrypt
from flask import Blueprint, jsonify

from security import connect_db, json_body, make_token, rate_limit

# Create a Blueprint for user login routes
login_bp = Blueprint('login', __name__)

# Checked when the email is unknown, so response time does not reveal which emails exist
DUMMY_HASH = bcrypt.hashpw(b"unused", bcrypt.gensalt()).decode('utf-8')


@login_bp.route('/userlogin', methods=['POST'])
@rate_limit(10, 300)
def user_login():
    conn = None
    try:
        data = json_body()
        email = data.get('email')
        password = data.get('password')

        if not isinstance(email, str) or not isinstance(password, str) or not email or not password:
            return jsonify({"success": False, "message": "Email and password are required"}), 400

        conn = connect_db()
        cursor = conn.cursor()

        # First, get account details
        cursor.execute("""
            SELECT account_id, password_hash, family_name
            FROM account_tbl
            WHERE email = %s
        """, (email,))
        account_row = cursor.fetchone()

        account_id, stored_password, familyname = account_row or (None, DUMMY_HASH, None)

        # Verify password
        matches = bcrypt.checkpw(password.encode('utf-8'), stored_password.encode('utf-8'))
        if not account_row or not matches:
            return jsonify({"success": False, "message": "Incorrect email or password"}), 400

        # Fetch members associated with this account
        cursor.execute("""
            SELECT member_id, name
            FROM member_tbl
            WHERE account_id = %s
        """, (account_id,))
        members = cursor.fetchall()

        # Prepare member data for response
        members_list = [
            {"member_id": str(member[0]), "name": member[1], "account_id": str(account_id)}
            for member in members
        ]

        # Return success response with member information
        return jsonify({
            "success": True,
            "message": "Login successful",
            "email": email,
            "familyname": familyname,
            "account_id": account_id,
            "token": make_token(account_id, stored_password),
            "members": members_list
        }), 200

    except Exception:
        logging.exception("login failed")
        return jsonify({"success": False, "message": "Server error"}), 500
    finally:
        if conn:
            conn.close()
