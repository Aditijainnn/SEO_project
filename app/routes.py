"""JSON API under /api."""
import csv
import io
import json
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone

from flask import Blueprint, Response, current_app, g, jsonify, request

from . import auth, keywords, visibility
from .config import COUNTRIES
from .db import get_db
from .utils import normalize_domain, utcnow_iso

api = Blueprint("api", __name__)


@api.before_request
def _require_header_on_writes():
    # Browsers cannot add a custom header cross-site without a CORS preflight, which we never grant.
    if request.method in ("POST", "PUT", "PATCH", "DELETE") and request.headers.get("X-Requested-With") != "rankseo":
        return jsonify(error="Missing X-Requested-With header."), 400


def _llm():
    return current_app.extensions["llm"]


def _json_body():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def _bad(message, fields=None, status=400):
    body = {"error": message}
    if fields:
        body["fields"] = fields
    return jsonify(body), status


# -- public -------------------------------------------------------------------------------
@api.get("/health")
def health():
    llm = _llm()
    return jsonify(status="ok", llm="live" if llm.live else "demo")


@api.get("/config")
def config():
    cfg, llm = current_app.config, _llm()
    return jsonify(
        llm_mode="live" if llm.live else "demo",
        web_search=bool(llm.live and llm.web_search),
        max_prompts=cfg["MAX_PROMPTS"],
        signup_enabled=cfg["ALLOW_SIGNUP"],
        countries=COUNTRIES,
    )


# -- auth ---------------------------------------------------------------------------------
@api.post("/auth/signup")
def signup():
    if not current_app.config["ALLOW_SIGNUP"]:
        return _bad("Sign-ups are closed on this server.", status=403)
    body = _json_body()
    email = (body.get("email") or "").strip().lower() if isinstance(body.get("email"), str) else ""
    password, name = body.get("password"), body.get("name", "")
    errors = auth.validate_credentials(email, password, name if isinstance(name, str) else "x" * 81)
    if errors:
        return _bad("Check the highlighted fields.", errors)
    try:
        db = get_db()
        cur = db.execute("INSERT INTO users (email, name, password_hash, created_at) VALUES (?, ?, ?, ?)",
                         (email, name.strip(), auth.hash_password(password), utcnow_iso()))
        db.commit()
    except sqlite3.IntegrityError:
        return _bad("An account with this email already exists.", {"email": "Already in use."}, 409)
    resp = jsonify(user={"id": cur.lastrowid, "email": email, "name": name.strip()})
    return auth.issue_cookie(resp, cur.lastrowid), 201


@api.post("/auth/login")
def login():
    body = _json_body()
    email = body.get("email").strip().lower() if isinstance(body.get("email"), str) else ""
    password = body.get("password") if isinstance(body.get("password"), str) else ""
    key = f"{auth.client_ip()}|{email}"
    if auth.too_many_attempts(key):
        return _bad("Too many failed attempts. Wait 15 minutes and try again.", status=429)
    row = get_db().execute("SELECT id, email, name, password_hash FROM users WHERE email = ?", (email,)).fetchone()
    if not auth.verify_password(row["password_hash"] if row else None, password) or row is None:
        auth.record_failure(key)
        return _bad("Email or password is incorrect.", status=401)
    auth.clear_failures(key)
    resp = jsonify(user={"id": row["id"], "email": row["email"], "name": row["name"]})
    return auth.issue_cookie(resp, row["id"])


@api.post("/auth/logout")
def logout():
    return auth.clear_cookie(jsonify(ok=True))


@api.get("/auth/me")
def me():
    user = auth.current_user()
    return jsonify(user=user)  # user is null when signed out; 200 keeps the browser console clean


# -- reports ------------------------------------------------------------------------------
def _quota_exceeded(user_id):
    since = (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    n = get_db().execute("SELECT COUNT(*) FROM reports WHERE user_id = ? AND created_at > ?", (user_id, since)).fetchone()[0]
    return n >= current_app.config["MAX_REPORTS_PER_DAY"]


def _create_report(rtype, title, payload, is_demo, job_fn):
    user = auth.current_user()
    rid = uuid.uuid4().hex
    now = utcnow_iso()
    db = get_db()
    db.execute(
        "INSERT INTO reports (id, user_id, type, title, status, progress, current_step, input, is_demo, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, 'PENDING', 0, 'Queued', ?, ?, ?, ?)",
        (rid, user["id"], rtype, title[:160], json.dumps(payload), int(is_demo), now, now),
    )
    db.commit()
    current_app.extensions["jobs"].submit(rid, job_fn)
    return jsonify(id=rid), 202


@api.post("/keyword-research")
@auth.login_required
def create_keyword_report():
    body = _json_body()
    keyword = " ".join(body.get("keyword").split()) if isinstance(body.get("keyword"), str) else ""
    country = (body.get("country") or "US").upper() if isinstance(body.get("country"), str) else "US"
    errors = {}
    if not (2 <= len(keyword) <= 100):
        errors["keyword"] = "Enter a keyword between 2 and 100 characters."
    if country not in COUNTRIES:
        errors["country"] = "Choose a country from the list."
    if errors:
        return _bad("Check the highlighted fields.", errors)
    if _quota_exceeded(auth.current_user()["id"]):
        return _bad("Daily report limit reached. Try again tomorrow.", status=429)

    llm = _llm()

    def job(progress):
        return keywords.build_report(keyword, country, llm, progress)

    return _create_report("keyword", f"Keyword research: {keyword}", {"keyword": keyword, "country": country}, False, job)


@api.post("/visibility")
@auth.login_required
def create_visibility_report():
    body = _json_body()
    errors = {}

    def text(field, lo, hi):
        v = body.get(field)
        return " ".join(v.split()) if isinstance(v, str) and lo <= len(" ".join(v.split())) <= hi else None

    brand = text("brand", 1, 60)
    category = text("category", 3, 80)
    if not brand:
        errors["brand"] = "Enter your brand name (up to 60 characters)."
    if not category:
        errors["category"] = "Describe what you sell, for example “project management software”."

    domain = None
    if body.get("domain"):
        domain = normalize_domain(body.get("domain")) if isinstance(body.get("domain"), str) else None
        if not domain:
            errors["domain"] = "Enter a domain like example.com."

    competitors = []
    raw = body.get("competitors") or []
    if not isinstance(raw, list) or len(raw) > 5:
        errors["competitors"] = "Add up to 5 competitors."
    else:
        for c in raw:
            c = " ".join(c.split()) if isinstance(c, str) else ""
            if c and len(c) <= 60 and c.lower() not in [x.lower() for x in competitors] and c.lower() != (brand or "").lower():
                competitors.append(c)

    max_prompts = current_app.config["MAX_PROMPTS"]
    prompts = []
    raw_p = body.get("prompts") or []
    if not isinstance(raw_p, list) or len(raw_p) > max_prompts:
        errors["prompts"] = f"Use up to {max_prompts} questions."
    else:
        for p in raw_p:
            p = " ".join(p.split()) if isinstance(p, str) else ""
            if p:
                if not (8 <= len(p) <= 200):
                    errors["prompts"] = "Each question must be 8 to 200 characters."
                    break
                prompts.append(p)

    if errors:
        return _bad("Check the highlighted fields.", errors)
    if _quota_exceeded(auth.current_user()["id"]):
        return _bad("Daily report limit reached. Try again tomorrow.", status=429)

    llm = _llm()
    params = {"brand": brand, "domain": domain, "category": category, "competitors": competitors, "prompts": prompts}

    def job(progress):
        return visibility.run_visibility(llm, params, progress, max_prompts)

    return _create_report("visibility", f"AI visibility: {brand} in {category}", params, not llm.live, job)


def _row_to_report(row, full=True):
    out = {
        "id": row["id"], "type": row["type"], "title": row["title"], "status": row["status"],
        "progress": row["progress"], "current_step": row["current_step"], "error": row["error"],
        "is_demo": bool(row["is_demo"]), "created_at": row["created_at"], "updated_at": row["updated_at"],
    }
    if full:
        out["input"] = json.loads(row["input"] or "{}")
        out["result"] = json.loads(row["result"]) if row["result"] else None
    return out


def _owned(report_id):
    return get_db().execute("SELECT * FROM reports WHERE id = ? AND user_id = ?",
                            (report_id, auth.current_user()["id"])).fetchone()


@api.get("/reports")
@auth.login_required
def list_reports():
    rtype = request.args.get("type")
    sql, args = "SELECT * FROM reports WHERE user_id = ?", [auth.current_user()["id"]]
    if rtype in ("keyword", "visibility"):
        sql += " AND type = ?"
        args.append(rtype)
    sql += " ORDER BY created_at DESC LIMIT 200"
    rows = get_db().execute(sql, args).fetchall()
    return jsonify(reports=[_row_to_report(r, full=False) for r in rows])


@api.get("/reports/<report_id>")
@auth.login_required
def get_report(report_id):
    row = _owned(report_id)
    if not row:
        return jsonify(error="Report not found."), 404
    return jsonify(report=_row_to_report(row))


@api.delete("/reports/<report_id>")
@auth.login_required
def delete_report(report_id):
    if not _owned(report_id):
        return jsonify(error="Report not found."), 404
    db = get_db()
    db.execute("DELETE FROM reports WHERE id = ?", (report_id,))
    db.commit()
    return jsonify(ok=True)


def _safe_cell(value):
    s = "" if value is None else str(value)
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") else s


@api.get("/reports/<report_id>/export.csv")
@auth.login_required
def export_csv(report_id):
    row = _owned(report_id)
    if not row:
        return jsonify(error="Report not found."), 404
    if row["status"] != "COMPLETED" or not row["result"]:
        return _bad("This report is not finished yet.", status=409)
    result = json.loads(row["result"])
    buf = io.StringIO()
    w = csv.writer(buf)
    if row["type"] == "keyword":
        urls = {cl["name"]: cl["suggested_url"] for cl in result["clusters"]}
        w.writerow(["keyword", "intent", "funnel_stage", "type", "competition_proxy", "cluster", "suggested_url", "source"])
        for k in result["keywords"]:
            w.writerow([_safe_cell(x) for x in (k["keyword"], k["intent"], k["funnel"], k["type"], k["competition"],
                                                 k["cluster"], urls.get(k["cluster"], ""), k["source"])])
    else:
        w.writerow(["question", "branded_question", "brand_mentioned", "brand_position", "brand_cited",
                    "competitors_mentioned", "cited_domains", "simulated"])
        for a in result["answers"]:
            if a.get("error"):
                w.writerow([_safe_cell(a["prompt"]), "", "", "", "", "", "", ""])
                continue
            w.writerow([_safe_cell(x) for x in (
                a["prompt"], a["branded"], a["brand_mentioned"], a["brand_rank"] or "", a["brand_cited"],
                "; ".join(a["competitors"]), "; ".join(sorted({s["domain"] for s in a["sources"]})), a["simulated"])])
    filename = f"rankseo-{row['type']}-{report_id[:8]}.csv"
    return Response(buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})
