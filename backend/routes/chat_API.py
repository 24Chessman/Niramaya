from flask import Blueprint, jsonify, g
import logging
import psycopg2

# Create a Blueprint for chat-related routes
chat_bp = Blueprint('chat', __name__)

from security import connect_db, json_body, require_auth

@chat_bp.route('/savechat', methods=['POST'])
@require_auth
def save_chat():
    conn = None
    cursor = None
    try:
        # Get data from the request body
        data = json_body()
        account_id = g.account_id
        member_id = data.get('member_id')
        user_input = data.get('user_input')
        bot_response = data.get('bot_response')
        model = data.get('model')

        if not all([account_id, member_id, user_input, bot_response, model]):
            return jsonify({"success": False, "message": "Missing required fields"}), 400

        # Convert IDs to integers
        member_id = int(member_id)

        # Establish database connection
        conn = connect_db()
        cursor = conn.cursor()

        # Insert chat history into the database
        cursor.execute("""
            INSERT INTO chat_history_tbl (account_id, member_id, user_input, bot_response, model)
            SELECT account_id, member_id, %s, %s, %s FROM member_tbl
            WHERE member_id = %s AND account_id = %s
            RETURNING history_id
        """, (user_input, bot_response, model, member_id, account_id))

        row = cursor.fetchone()
        if not row:
            return jsonify({"success": False, "message": "Member not found"}), 404
        history_id = row[0]
        conn.commit()

        # Close cursor and connection
        cursor.close()
        conn.close()

        return jsonify({
            "success": True,
            "message": "Chat history saved successfully",
            "history_id": history_id
        }), 200

    except psycopg2.Error:
        logging.exception("request failed")
        return jsonify({"success": False, "message": "Server error"}), 500
    except ValueError as e:
        return jsonify({"success": False, "message": "Invalid ID format"}), 400
    except Exception:
        logging.exception("request failed")
        return jsonify({"success": False, "message": "Server error"}), 500
    finally:
        if cursor:
            cursor.close()
        if conn:
            conn.close()


@chat_bp.route('/getchat', methods=['POST'])
@require_auth
def get_chat():
    conn = None
    cursor = None
    try:
        data = json_body()
        account_id = g.account_id
        member_id = data.get('member_id')
        if not account_id or not member_id:
            return jsonify({"success": False, "message": "Account ID and Member ID are required"}), 400

        member_id = int(member_id)
        conn = connect_db()
        cursor = conn.cursor()
        cursor.execute("select history_id,user_input,bot_response,model,timestamp from chat_history_tbl where account_id=%s and member_id=%s ORDER BY timestamp DESC",(account_id,member_id))
        history = cursor.fetchall()

        history_list = [
            {"history_id": h[0], "question": h[1], "response": h[2], "model": h[3], "timestamp": h[4].isoformat()}
            for h in history
        ]

        cursor.close()
        conn.close()

        return jsonify({
            "success": True,
            "message": "Chat history retrieved successfully",
            "history": history_list
        }), 200

    except psycopg2.Error:
        logging.exception("request failed")
        return jsonify({"success": False, "message": "Server error"}), 500
    except Exception:
        logging.exception("request failed")
        return jsonify({"success": False, "message": "Server error"}), 500
    finally:
        if cursor:
            cursor.close()
        if conn:
            conn.close()


@chat_bp.route('/deletechat', methods=['POST'])
@require_auth
def delete_chat():
    conn = None
    cursor = None
    try:
        data = json_body()
        account_id = g.account_id
        member_id = data.get('member_id')
        history_id = data.get('history_id')
        if not account_id or not member_id or not history_id:
            return jsonify({"success": False, "message": "Account ID, Member ID, and History ID are required"}), 400

        member_id = int(member_id)
        history_id = int(history_id)
        conn = connect_db()
        cursor = conn.cursor()
        cursor.execute("""
            DELETE FROM chat_history_tbl 
            WHERE account_id = %s AND member_id = %s AND history_id = %s
        """, (account_id, member_id, history_id))
        conn.commit()

        if cursor.rowcount == 0:
            return jsonify({"success": False, "message": "No matching history found"}), 404

        cursor.close()
        conn.close()

        return jsonify({
            "success": True,
            "message": "Chat history deleted successfully"
        }), 200

    except psycopg2.Error:
        logging.exception("request failed")
        return jsonify({"success": False, "message": "Server error"}), 500
    except Exception:
        logging.exception("request failed")
        return jsonify({"success": False, "message": "Server error"}), 500
    finally:
        if cursor:
            cursor.close()
        if conn:
            conn.close()