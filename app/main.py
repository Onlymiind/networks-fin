import os
import time
from uuid import UUID

import psycopg
from flask import Flask, Response, g, jsonify, render_template, request
from prometheus_client import CollectorRegistry, Counter, Histogram, generate_latest


def connect():
    url = os.environ.get("DATABASE_URL")
    if url:
        return psycopg.connect(url, connect_timeout=2, options="-c statement_timeout=5000")
    return psycopg.connect(
        host=os.environ["PGHOST"],
        dbname=os.environ["PGDATABASE"],
        user=os.environ["PGUSER"],
        password=os.environ["PGPASSWORD"],
        sslmode="verify-full",
        sslrootcert="/etc/postgresql/ca.crt",
        connect_timeout=2,
        options="-c statement_timeout=5000",
    )


def create_app():
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = 4096
    registry = CollectorRegistry()
    requests = Counter(
        "notes_http_requests_total",
        "HTTP responses",
        ["method", "route", "status"],
        registry=registry,
    )
    latency = Histogram(
        "notes_http_request_seconds", "HTTP request duration", ["route"], registry=registry
    )

    @app.before_request
    def start_timer():
        g.started = time.monotonic()

    @app.after_request
    def observe(response):
        route = request.url_rule.rule if request.url_rule else "unmatched"
        if route != "/metrics":
            requests.labels(request.method, route, str(response.status_code)).inc()
            latency.labels(route).observe(time.monotonic() - g.started)
        response.headers["X-Served-By"] = os.environ.get("HOSTNAME", "local")
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Strict-Transport-Security"] = "max-age=31536000"
        return response

    @app.errorhandler(psycopg.Error)
    def database_error(error):
        app.logger.warning("Database temporarily unavailable: %s", type(error).__name__)
        return jsonify(error="Database temporarily unavailable; retry with the same note ID"), 503

    @app.get("/healthz")
    def health():
        return jsonify(status="ok")

    @app.get("/readyz")
    def ready():
        with connect() as connection:
            writable = connection.execute("SELECT NOT pg_is_in_recovery()").fetchone()[0]
        return (jsonify(status="ready"), 200) if writable else (jsonify(status="standby"), 503)

    @app.get("/metrics")
    def metrics():
        return Response(generate_latest(registry), content_type="text/plain; version=0.0.4")

    @app.get("/")
    def index():
        return render_template("index.html")

    @app.get("/api/notes")
    def list_notes():
        with connect() as connection:
            rows = connection.execute(
                "SELECT id, body, created_at FROM notes ORDER BY created_at DESC LIMIT 100"
            ).fetchall()
        return jsonify(
            notes=[
                {"id": str(row[0]), "text": row[1], "created_at": row[2].isoformat()}
                for row in rows
            ]
        )

    @app.get("/api/notes/<uuid:note_id>")
    def get_note(note_id):
        with connect() as connection:
            row = connection.execute("SELECT body FROM notes WHERE id = %s", (note_id,)).fetchone()
        if row is None:
            return jsonify(error="Not found"), 404
        return jsonify(id=str(note_id), text=row[0])

    @app.put("/api/notes/<uuid:note_id>")
    def put_note(note_id: UUID):
        payload = request.get_json(silent=True)
        body = payload.get("text") if isinstance(payload, dict) else None
        if not isinstance(body, str) or not body.strip() or len(body) > 500:
            return jsonify(error="text must contain 1–500 characters"), 400
        with connect() as connection:
            inserted = connection.execute(
                "INSERT INTO notes (id, body) VALUES (%s, %s) ON CONFLICT (id) DO NOTHING "
                "RETURNING id",
                (note_id, body),
            ).fetchone()
            saved = connection.execute(
                "SELECT body FROM notes WHERE id = %s", (note_id,)
            ).fetchone()[0]
            if saved != body:
                return jsonify(error="ID already belongs to a different note"), 409
        return jsonify(id=str(note_id), text=saved), 201 if inserted else 200

    return app
