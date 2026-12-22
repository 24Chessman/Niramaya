import os

import security  # loads backend/.env before the routes read it
from flask import Flask
from flask_cors import CORS
from routes.register_API import register_bp
from routes.user_login_API import login_bp
from routes.ask_AI_API import AI_bp
from routes.chat_API import chat_bp
from routes.member_API import member_bp
from routes.password_reset_API import password_reset_bp

FRONTEND_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "frontend")

# Initialize Flask app, serving the frontend from the same origin
app = Flask(__name__, static_folder=FRONTEND_DIR, static_url_path="")
app.config["MAX_CONTENT_LENGTH"] = 64 * 1024

# Only these origins may call the API from a browser (5500 = VS Code Live Server)
CORS(app, origins=os.environ.get(
    "ALLOWED_ORIGINS",
    "http://localhost:5000,http://127.0.0.1:5500,http://localhost:5500",
).split(","))

# Register Blueprints
app.register_blueprint(register_bp)
app.register_blueprint(login_bp)
app.register_blueprint(AI_bp)
app.register_blueprint(chat_bp)
app.register_blueprint(member_bp)
app.register_blueprint(password_reset_bp)


@app.route("/")
def index():
    return app.send_static_file("home.html")


if __name__ == "__main__":
    app.run(debug=os.environ.get("FLASK_DEBUG") == "1", host="127.0.0.1", port=5000)
