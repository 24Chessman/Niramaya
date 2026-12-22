import logging

import bcrypt
import psycopg2
from flask import Blueprint, jsonify

from security import connect_db, json_body, make_token, rate_limit

# Create a Blueprint for register routes
register_bp = Blueprint('register', __name__)


@register_bp.route('/register', methods=['POST'])
@rate_limit(10, 3600)
def register_user():
    conn = None
    try:
        data = json_body()
        fname = data.get('fname')
        email = data.get('email')
        password = data.get('password')

        if not all(isinstance(v, str) and v for v in (fname, email, password)):
            return jsonify({"success": False, "message": "Email, family name and password are required"}), 400

        hashed_psw = bcrypt.hashpw(password.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')
        conn = connect_db()
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO account_tbl (email, password_hash, family_name) VALUES (%s, %s, %s) RETURNING account_id",
            (email, hashed_psw, fname)
        )
        account_id = cursor.fetchone()[0]
        conn.commit()
        return jsonify({"success": True, "account_id": account_id,
                        "token": make_token(account_id, hashed_psw),
                        "message": "Registration successful"}), 200

    except psycopg2.IntegrityError:
        return jsonify({"success": False, "message": "Email already exists"}), 400
    except Exception:
        logging.exception("register failed")
        return jsonify({"success": False, "message": "Server error"}), 500
    finally:
        if conn:
            conn.close()
