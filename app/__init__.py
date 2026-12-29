import os
from dotenv import load_dotenv
from flask import Flask


def create_app(data_file=None):
    load_dotenv()
    app = Flask(__name__)

    secret_key = os.environ.get('SECRET_KEY')
    if not secret_key:
        secret_key = os.urandom(32)
        app.logger.warning('SECRET_KEY is not set; using an ephemeral key for this process.')

    default_data_file = os.path.abspath(
        os.path.join(app.root_path, '..', 'data', 'db.json')
    )

    app.config.update(
        SECRET_KEY=secret_key,
        UPLOAD_FOLDER=os.path.join(os.path.dirname(__file__), 'static', 'qrcodes'),
        LOGO_FOLDER=os.path.join(os.path.dirname(__file__), 'static', 'logos'),
        DATA_FILE=data_file or os.environ.get('DATA_FILE') or default_data_file,
        BASE_URL=os.environ.get('BASE_URL'),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE='Lax',
        MAX_CONTENT_LENGTH=5 * 1024 * 1024,  # 5 MB upload limit
    )

    from app.db import init_db
    init_db(app.config['DATA_FILE'])

    from app.routes import bp
    app.register_blueprint(bp)

    return app
