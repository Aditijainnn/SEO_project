"""RankSEO: keyword research and AI search visibility."""
import logging
import os

from flask import Flask, jsonify, request, send_from_directory
from werkzeug.middleware.proxy_fix import ProxyFix

from . import db as dbmod
from .config import load_config
from .jobs import JobRunner
from .llm import LLMClient

STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")

CSP = ("default-src 'self'; script-src 'self'; style-src 'self' https://fonts.googleapis.com; "
       "font-src https://fonts.gstatic.com; img-src 'self' data:; connect-src 'self'; "
       "frame-ancestors 'none'; base-uri 'self'; form-action 'self'")


def create_app(overrides=None):
    cfg = load_config(overrides)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    app = Flask(__name__, static_folder=None)
    app.config.update(cfg)

    hops = cfg["TRUST_PROXY_HOPS"]
    if hops:
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=hops, x_proto=hops, x_host=hops)

    dbmod.init_db(cfg["DATABASE_PATH"])
    dbmod.register(app)
    app.extensions["llm"] = LLMClient(cfg)
    app.extensions["jobs"] = JobRunner(cfg["DATABASE_PATH"], cfg["JOB_WORKERS"], sync=cfg["JOB_SYNC"])

    from .routes import api
    app.register_blueprint(api, url_prefix="/api")

    @app.get("/")
    def index():
        return send_from_directory(STATIC_DIR, "index.html", max_age=0)

    @app.get("/<path:filename>")
    def assets(filename):
        if filename.startswith("api/"):
            return jsonify(error="Not found."), 404
        return send_from_directory(STATIC_DIR, filename, max_age=0)

    @app.after_request
    def headers(resp):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        resp.headers.setdefault("Content-Security-Policy", CSP)
        if request.path.startswith("/api/"):
            resp.headers["Cache-Control"] = "no-store"
        if cfg["COOKIE_SECURE"]:
            resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
        return resp

    def _json_error(status, message):
        def handler(_e):
            if request.path.startswith("/api/"):
                return jsonify(error=message), status
            return message, status
        return handler

    app.register_error_handler(404, _json_error(404, "Not found."))
    app.register_error_handler(405, _json_error(405, "Method not allowed."))
    app.register_error_handler(413, _json_error(413, "Request is too large."))
    app.register_error_handler(500, _json_error(500, "Internal server error."))

    return app
