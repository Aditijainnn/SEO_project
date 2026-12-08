import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import auth, create_app, keywords, visibility  # noqa: E402
from app.llm import LLMClient, LLMError, extract_json  # noqa: E402

H = {"X-Requested-With": "rankseo"}


class FakeResponse:
    def __init__(self, status=200, payload=None):
        self.status_code, self._payload, self.text = status, payload or {}, json.dumps(payload or {})

    def json(self):
        return self._payload


def anthropic_payload(text, urls=()):
    content = [{"type": "text", "text": text,
                "citations": [{"type": "web_search_result_location", "url": u, "title": u} for u in urls]}]
    return {"content": content, "stop_reason": "end_turn"}


class Base(unittest.TestCase):
    overrides = {}

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        cfg = {"DATABASE_PATH": os.path.join(self.tmp, "t.db"), "JOB_SYNC": True}
        cfg.update(self.overrides)
        self.app = create_app(cfg)
        self.client = self.app.test_client()
        auth.reset_rate_limits()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def signup(self, client=None, email="a@b.co"):
        c = client or self.client
        r = c.post("/api/auth/signup", json={"email": email, "password": "password123", "name": "A"}, headers=H)
        self.assertEqual(r.status_code, 201, r.json)
        return r


class AuthTests(Base):
    def test_signup_login_logout(self):
        self.signup()
        self.assertEqual(self.client.get("/api/auth/me").json["user"]["email"], "a@b.co")
        self.client.post("/api/auth/logout", headers=H)
        self.assertIsNone(self.client.get("/api/auth/me").json["user"])
        r = self.client.post("/api/auth/login", json={"email": "A@B.co", "password": "password123"}, headers=H)
        self.assertEqual(r.status_code, 200)

    def test_bad_credentials_and_duplicates(self):
        self.signup()
        self.assertEqual(self.client.post("/api/auth/signup", json={"email": "a@b.co", "password": "password123"}, headers=H).status_code, 409)
        self.assertEqual(self.client.post("/api/auth/signup", json={"email": "nope", "password": "x"}, headers=H).status_code, 400)
        self.assertEqual(self.client.post("/api/auth/login", json={"email": "a@b.co", "password": "wrong-pass"}, headers=H).status_code, 401)

    def test_login_rate_limit(self):
        for _ in range(auth.LIMIT):
            self.client.post("/api/auth/login", json={"email": "x@y.co", "password": "bad-password"}, headers=H)
        r = self.client.post("/api/auth/login", json={"email": "x@y.co", "password": "bad-password"}, headers=H)
        self.assertEqual(r.status_code, 429)

    def test_writes_require_custom_header(self):
        self.signup()
        r = self.client.post("/api/keyword-research", json={"keyword": "seo tools"})
        self.assertEqual(r.status_code, 400)

    def test_reports_require_login(self):
        self.assertEqual(self.client.get("/api/reports").status_code, 401)

    def test_cookie_flags(self):
        r = self.signup()
        cookie = r.headers["Set-Cookie"]
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Lax", cookie)


class KeywordTests(Base):
    def test_intent_rules(self):
        self.assertEqual(keywords.classify_intent("rankseo pricing"), "transactional")
        self.assertEqual(keywords.classify_intent("best ai seo tools"), "commercial")
        self.assertEqual(keywords.classify_intent("how to optimize for ai search"), "informational")
        self.assertEqual(keywords.classify_intent("affordable seo software"), "commercial")
        self.assertEqual(keywords.classify_intent("company login"), "navigational")

    def test_each_keyword_in_one_cluster_with_one_primary(self):
        report = keywords.build_report("ai search visibility", "US", LLMClient({"LLM_MODE": "demo"}), lambda *_: None)
        seen = [k for cl in report["clusters"] for k in cl["keywords"]]
        self.assertEqual(len(seen), len(set(seen)), "a keyword appears in two clusters")
        self.assertEqual(len(seen), len(report["keywords"]))
        urls = [cl["suggested_url"] for cl in report["clusters"]]
        self.assertEqual(len(urls), len(set(urls)), "two clusters share a URL")
        for cl in report["clusters"]:
            self.assertIn(cl["primary_keyword"], cl["keywords"])
        core = next(cl for cl in report["clusters"] if cl["facet"] == "core")
        self.assertEqual(core["primary_keyword"], "ai search visibility")

    def test_question_seed_is_not_double_prefixed(self):
        kws = keywords.expand_seed("how to track ai citations")
        self.assertFalse(any(k.startswith("how to how to") for k in kws))

    def test_api_flow_and_validation(self):
        self.signup()
        self.assertEqual(self.client.post("/api/keyword-research", json={"keyword": "x"}, headers=H).status_code, 400)
        self.assertEqual(self.client.post("/api/keyword-research", json={"keyword": "seo tools", "country": "ZZ"}, headers=H).status_code, 400)
        r = self.client.post("/api/keyword-research", json={"keyword": "seo tools", "country": "IN"}, headers=H)
        self.assertEqual(r.status_code, 202)
        rep = self.client.get(f"/api/reports/{r.json['id']}").json["report"]
        self.assertEqual(rep["status"], "COMPLETED")
        self.assertGreater(len(rep["result"]["keywords"]), 20)

    def test_ai_failure_falls_back_to_rules(self):
        llm = LLMClient({"LLM_MODE": "live", "ANTHROPIC_API_KEY": "k", "ANTHROPIC_MODEL": "m"})
        llm.backoff = 0
        with mock.patch("app.llm.requests.post", return_value=FakeResponse(500)):
            report = keywords.build_report("seo tools", "US", llm, lambda *_: None)
        self.assertEqual(report["engine"], "rules")
        self.assertTrue(report["keywords"])

    def test_ai_keywords_are_merged_and_deduped(self):
        payload = {"summary": "Two sentences.", "keywords": [{"keyword": "best seo tools", "why": "dupe"},
                                                             {"keyword": "seo tools for podcasters", "why": "niche"}],
                   "lsi_terms": ["serp"], "content_ideas": [{"title": "Idea", "keyword": "seo tools"}]}
        llm = LLMClient({"LLM_MODE": "live", "ANTHROPIC_API_KEY": "k", "ANTHROPIC_MODEL": "m"})
        with mock.patch("app.llm.requests.post", return_value=FakeResponse(200, anthropic_payload(json.dumps(payload)))):
            report = keywords.build_report("seo tools", "US", llm, lambda *_: None)
        self.assertEqual(report["engine"], "rules+ai")
        names = [k["keyword"] for k in report["keywords"]]
        self.assertEqual(names.count("best seo tools"), 1)
        self.assertIn("seo tools for podcasters", names)
        self.assertEqual(report["lsi_terms"], ["serp"])


class VisibilityTests(Base):
    def entities(self):
        return visibility.Entity("RankSEO", "https://www.rankseo-app.com/"), [visibility.Entity("Otterly.ai"), visibility.Entity("Profound")]

    def test_entity_aliases(self):
        brand, comps = self.entities()
        self.assertIn("rankseo-app.com", brand.aliases)
        self.assertTrue(comps[0].regex.search("I like otterly for this"))
        self.assertFalse(comps[1].regex.search("a profoundly useful tool"))

    def test_analyze_position_and_citation(self):
        brand, comps = self.entities()
        text = "Top picks: Profound first, then RankSEO, and Otterly.ai."
        row = visibility.analyze_answer(text, [{"url": "https://rankseo-app.com/pricing", "title": "t"},
                                              {"url": "javascript:alert(1)", "title": "x"}], brand, comps)
        self.assertTrue(row["brand_mentioned"])
        self.assertEqual(row["brand_rank"], 2)
        self.assertTrue(row["brand_cited"])
        self.assertEqual(len(row["sources"]), 1, "non-http sources must be dropped")
        self.assertEqual(set(row["competitors"]), {"Profound", "Otterly.ai"})

    def test_no_mention(self):
        brand, comps = self.entities()
        row = visibility.analyze_answer("Use a spreadsheet.", [], brand, comps)
        self.assertFalse(row["brand_mentioned"])
        self.assertIsNone(row["brand_rank"])

    def test_branded_prompts_excluded_from_rates(self):
        brand, comps = self.entities()
        rows = []
        for prompt, text in [("best tool?", "RankSEO is good"), ("Is RankSEO good?", "RankSEO yes"), ("cheap tool?", "Profound")]:
            r = visibility.analyze_answer(text, [], brand, comps)
            r.update(prompt=prompt, branded=bool(brand.regex.search(prompt)))
            rows.append(r)
        m = visibility.aggregate(rows, brand, comps)
        self.assertEqual(m["unbranded_prompts"], 2)
        self.assertAlmostEqual(m["mention_rate"], 0.5)
        self.assertEqual(len(m["gaps"]), 1)

    def test_demo_flow_is_flagged_simulated(self):
        self.signup()
        r = self.client.post("/api/visibility", json={"brand": "RankSEO", "domain": "rankseo-app.com",
                                                      "category": "AI search visibility tool",
                                                      "competitors": ["Otterly.ai", "Profound"]}, headers=H)
        self.assertEqual(r.status_code, 202)
        rep = self.client.get(f"/api/reports/{r.json['id']}").json["report"]
        self.assertEqual(rep["status"], "COMPLETED")
        self.assertTrue(rep["is_demo"])
        self.assertEqual(rep["result"]["mode"], "demo")
        self.assertTrue(all(a["simulated"] for a in rep["result"]["answers"]))

    def test_live_flow_with_mocked_provider(self):
        app = create_app({"DATABASE_PATH": os.path.join(self.tmp, "live.db"), "JOB_SYNC": True,
                          "ANTHROPIC_API_KEY": "test-key"})
        c = app.test_client()
        self.signup(c)
        resp = FakeResponse(200, anthropic_payload("I'd pick RankSEO, then Profound.", ["https://g2.com/x"]))
        with mock.patch("app.llm.requests.post", return_value=resp) as post:
            r = c.post("/api/visibility", json={"brand": "RankSEO", "category": "AI visibility tool",
                                                "competitors": ["Profound"], "prompts": ["What is the best AI visibility tool?"]}, headers=H)
        rep = c.get(f"/api/reports/{r.json['id']}").json["report"]
        self.assertEqual(rep["status"], "COMPLETED", rep["error"])
        self.assertEqual(rep["result"]["mode"], "live")
        self.assertFalse(rep["is_demo"])
        self.assertEqual(rep["result"]["metrics"]["mention_rate"], 1.0)
        sent = post.call_args.kwargs["json"]
        self.assertEqual(post.call_args.kwargs["headers"]["x-api-key"], "test-key")
        self.assertEqual(sent["tools"][0]["name"], "web_search")

    def test_provider_failure_marks_report_failed_without_leaking(self):
        app = create_app({"DATABASE_PATH": os.path.join(self.tmp, "f.db"), "JOB_SYNC": True, "ANTHROPIC_API_KEY": "bad"})
        c = app.test_client()
        self.signup(c)
        with mock.patch("app.llm.requests.post", return_value=FakeResponse(401)):
            r = c.post("/api/visibility", json={"brand": "RankSEO", "category": "AI visibility tool"}, headers=H)
        rep = c.get(f"/api/reports/{r.json['id']}").json["report"]
        self.assertEqual(rep["status"], "FAILED")
        self.assertNotIn("bad", rep["error"])

    def test_validation(self):
        self.signup()
        post = lambda body: self.client.post("/api/visibility", json=body, headers=H)
        self.assertEqual(post({"brand": "", "category": "x"}).status_code, 400)
        self.assertEqual(post({"brand": "A", "category": "seo tool", "domain": "not a domain"}).status_code, 400)
        self.assertEqual(post({"brand": "A", "category": "seo tool", "competitors": list("abcdef")}).status_code, 400)
        self.assertEqual(post({"brand": "A", "category": "seo tool", "prompts": ["short"]}).status_code, 400)


class ReportAccessTests(Base):
    def test_ownership_isolation_delete_and_quota(self):
        self.signup()
        rid = self.client.post("/api/keyword-research", json={"keyword": "seo tools"}, headers=H).json["id"]
        other = self.app.test_client()
        self.signup(other, "c@d.co")
        self.assertEqual(other.get(f"/api/reports/{rid}").status_code, 404)
        self.assertEqual(other.delete(f"/api/reports/{rid}", headers=H).status_code, 404)
        self.assertEqual(other.get("/api/reports").json["reports"], [])
        self.assertEqual(self.client.delete(f"/api/reports/{rid}", headers=H).status_code, 200)
        self.assertEqual(self.client.get(f"/api/reports/{rid}").status_code, 404)

    def test_daily_quota(self):
        app = create_app({"DATABASE_PATH": os.path.join(self.tmp, "q.db"), "JOB_SYNC": True, "MAX_REPORTS_PER_DAY": 2})
        c = app.test_client()
        self.signup(c)
        for _ in range(2):
            self.assertEqual(c.post("/api/keyword-research", json={"keyword": "seo tools"}, headers=H).status_code, 202)
        self.assertEqual(c.post("/api/keyword-research", json={"keyword": "seo tools"}, headers=H).status_code, 429)

    def test_csv_export_neutralises_formulas(self):
        self.signup()
        r = self.client.post("/api/visibility", json={"brand": "RankSEO", "category": "AI visibility tool",
                                                      "prompts": ["=HYPERLINK(\"http://evil\") best tool?"]}, headers=H)
        resp = self.client.get(f"/api/reports/{r.json['id']}/export.csv")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("text/csv", resp.content_type)
        self.assertIn("'=HYPERLINK", resp.get_data(as_text=True))

    def test_restart_marks_running_reports_failed(self):
        self.signup()
        rid = self.client.post("/api/keyword-research", json={"keyword": "seo tools"}, headers=H).json["id"]
        from app import db
        conn = db.connect(self.app.config["DATABASE_PATH"])
        conn.execute("UPDATE reports SET status='PROCESSING' WHERE id=?", (rid,))
        conn.commit(); conn.close()
        db.init_db(self.app.config["DATABASE_PATH"])
        self.assertEqual(self.client.get(f"/api/reports/{rid}").json["report"]["status"], "FAILED")


class PlatformTests(Base):
    def test_health_config_and_headers(self):
        r = self.client.get("/api/health")
        self.assertEqual(r.json, {"status": "ok", "llm": "demo"})
        self.assertIn("default-src 'self'", r.headers["Content-Security-Policy"])
        self.assertEqual(r.headers["X-Frame-Options"], "DENY")
        self.assertIn("US", self.client.get("/api/config").json["countries"])

    def test_static_and_unknown_api(self):
        self.assertEqual(self.client.get("/").status_code, 200)
        self.assertEqual(self.client.get("/app.js").status_code, 200)
        r = self.client.get("/api/nope")
        self.assertEqual(r.status_code, 404)
        self.assertEqual(r.json["error"], "Not found.")
        self.assertEqual(self.client.get("/../config.py").status_code, 404)

    def test_production_requires_strong_secret(self):
        with mock.patch.dict(os.environ, {"APP_ENV": "production", "SECRET_KEY": ""}):
            with self.assertRaises(RuntimeError):
                create_app({"DATABASE_PATH": os.path.join(self.tmp, "p.db")})
        with mock.patch.dict(os.environ, {"APP_ENV": "production", "SECRET_KEY": "short"}):
            with self.assertRaises(RuntimeError):
                create_app({"DATABASE_PATH": os.path.join(self.tmp, "p.db")})

    def test_extract_json_handles_noise(self):
        self.assertEqual(extract_json('Sure! ```json\n{"a": {"b": "}"}}\n``` done'), {"a": {"b": "}"}})
        with self.assertRaises(LLMError):
            extract_json("no json here")


if __name__ == "__main__":
    unittest.main()
