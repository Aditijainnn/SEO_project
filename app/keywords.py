"""Keyword research.

Works offline with a rules engine (expansion, intent, funnel stage, clustering, one primary
keyword per suggested page). When an AI provider is configured it also asks the model for
conversational queries, related terms and content ideas, then merges them in.

There is no search-volume or keyword-difficulty data here. `competition` is a heuristic
proxy (query length and intent) and is labelled that way in the UI and exports.
"""
import re

from .config import COUNTRIES
from .llm import LLMError
from .utils import slugify

QUESTION_WORDS = ("how", "what", "why", "when", "where", "which", "who", "can", "does", "do", "is", "are", "should")

NAV_TERMS = ("login", "log in", "sign in", "contact", "support", "careers", "official site")
TRANSACTIONAL_TERMS = ("pricing", "price", "prices", "cost", "buy", "free trial", "demo", "coupon",
                       "discount", "plans", "subscribe", "quote", "sign up", "signup", "download")
STRONG_COMMERCIAL_TERMS = ("best", "top", "vs", "versus", "alternative", "alternatives", "review",
                           "reviews", "compare", "comparison", "compared", "affordable", "cheap", "cheapest")
WEAK_COMMERCIAL_TERMS = ("tool", "tools", "software", "platform", "platforms", "service", "services",
                         "agency", "agencies", "solution", "solutions", "app")
INFO_TERMS = ("how to", "guide", "checklist", "template", "templates", "example", "examples",
              "tutorial", "ideas", "tips", "steps", "meaning", "definition", "explained", "learn")

COMPETITION_ORDER = {"low": 0, "medium": 1, "high": 2}
LEVELS = ["low", "medium", "high"]

FACETS = {
    "comparison": ("Comparisons and alternatives", "Comparison page", "/compare/{slug}/"),
    "pricing": ("Pricing and plans", "Pricing page", "/pricing/"),
    "howto": ("How-to guides", "Blog guide", "/blog/{slug}/"),
    "definition": ("Definitions and explainers", "Explainer article", "/blog/{slug}/"),
    "tools": ("Tools and software", "Landing page", "/{slug}/"),
    "audience": ("Audience-specific", "Use-case landing page", "/{slug}/"),
    "core": ("Core topic", "Hub page", "/{slug}/"),
}


def _has(text, terms):
    pattern = r"\b(?:%s)\b" % "|".join(re.escape(t) for t in terms)
    return re.search(pattern, text) is not None


def classify_intent(keyword):
    kw = keyword.lower().strip()
    first = kw.split(" ", 1)[0]
    if _has(kw, NAV_TERMS):
        return "navigational"
    if _has(kw, TRANSACTIONAL_TERMS):
        return "transactional"
    if _has(kw, STRONG_COMMERCIAL_TERMS):
        return "commercial"
    if first in QUESTION_WORDS or _has(kw, INFO_TERMS):
        return "informational"
    if _has(kw, WEAK_COMMERCIAL_TERMS):
        return "commercial"
    return "informational"


def funnel_stage(intent):
    return {"informational": "TOFU", "commercial": "MOFU"}.get(intent, "BOFU")


def keyword_type(keyword):
    n = len(keyword.split())
    return "head" if n <= 2 else "body" if n == 3 else "long-tail"


def competition_proxy(keyword, intent):
    n = len(keyword.split())
    level = 2 if n <= 2 else 1 if n == 3 else 0
    if intent in ("commercial", "transactional"):
        level += 1
    elif keyword.split(" ", 1)[0].lower() in QUESTION_WORDS:
        level -= 1
    return LEVELS[max(0, min(2, level))]


def facet_of(keyword):
    kw = keyword.lower()
    if _has(kw, ("vs", "versus", "alternative", "alternatives", "compare", "comparison", "compared")):
        return "comparison"
    if _has(kw, ("pricing", "price", "prices", "cost", "plans", "free", "cheap", "affordable")):
        return "pricing"
    if _has(kw, ("how to", "how do", "how can", "guide", "tutorial", "steps", "checklist", "template",
                 "templates", "examples", "tips")):
        return "howto"
    if _has(kw, ("what is", "what are", "meaning", "definition", "why", "explained")):
        return "definition"
    if _has(kw, WEAK_COMMERCIAL_TERMS + ("best", "top")):
        return "tools"
    if " for " in f" {kw} ":
        return "audience"
    return "core"


def _norm_key(keyword):
    tokens = re.findall(r"[a-z0-9]+", keyword.lower())
    stem = [t[:-1] if len(t) > 3 and t.endswith("s") else t for t in tokens]
    return frozenset(stem)


def expand_seed(seed):
    """Deterministic keyword expansion around a seed."""
    s = seed.strip().rstrip("?").strip()
    starts_with_question = s.split(" ", 1)[0].lower() in QUESTION_WORDS
    out = []

    if not starts_with_question:
        out += [f"how to {s}", f"what is {s}", f"why {s} matters", f"best {s}", f"top {s}",
                f"free {s}", f"affordable {s}", f"is {s} worth it", f"how does {s} work",
                f"what is the best {s}", f"which {s} should I use", f"how do I get started with {s}"]
    out.append(s)
    for suffix in ("tool", "software", "platform", "checklist", "template", "examples", "guide",
                   "tutorial", "pricing", "cost", "alternatives", "comparison", "for beginners",
                   "for agencies", "for small business", "for saas", "for ecommerce", "step by step",
                   "best practices", "mistakes to avoid"):
        out.append(f"{s} {suffix}")
    out += [f"{s} vs traditional seo", f"can {s} help small businesses"]
    return out


def build_report(seed, country, llm, progress):
    seed = " ".join(seed.split())
    progress(10, "Expanding the seed keyword")

    candidates = [{"keyword": k, "source": "rules", "why": ""} for k in expand_seed(seed)]
    summary, lsi_terms, ai_ideas, engine = "", [], [], "rules"

    if llm.live:
        progress(30, "Asking the AI model for conversational queries")
        country_name = COUNTRIES.get(country, country)
        prompt = (
            f"Seed keyword: {seed}\nTarget market: {country_name}\n\n"
            "Return a JSON object with these keys:\n"
            '- "summary": two sentences on the search-intent landscape for this topic.\n'
            '- "keywords": up to 25 objects {"keyword": str, "why": str}. Realistic queries people type '
            "into search engines or ask AI assistants. Mix informational, commercial and transactional "
            "intent. Prefer 3-7 word long-tail queries. No duplicates.\n"
            '- "lsi_terms": up to 12 semantically related terms (strings).\n'
            '- "content_ideas": up to 5 objects {"title": str, "keyword": str}.\n'
            "Do not include search volumes or difficulty scores."
        )
        try:
            data = llm.ask_json(prompt, system="You are an SEO strategist. Reply with JSON only.", max_tokens=2200)
            engine = "rules+ai"
            summary = str(data.get("summary") or "")[:600]
            for item in (data.get("keywords") or [])[:25]:
                if isinstance(item, dict) and isinstance(item.get("keyword"), str):
                    kw = " ".join(item["keyword"].split())[:120]
                    if 2 <= len(kw) <= 120:
                        candidates.append({"keyword": kw, "source": "ai", "why": str(item.get("why") or "")[:200]})
            lsi_terms = [str(t)[:80] for t in (data.get("lsi_terms") or [])[:12] if isinstance(t, str)]
            for idea in (data.get("content_ideas") or [])[:5]:
                if isinstance(idea, dict) and idea.get("title"):
                    ai_ideas.append({"title": str(idea["title"])[:140], "keyword": str(idea.get("keyword") or "")[:120]})
        except LLMError:
            # AI is an enhancement here; the rules result is still useful.
            engine = "rules"
            summary = "The AI model could not be reached, so this report uses the built-in rules only."

    progress(60, "Classifying intent and funnel stage")
    seen, keywords = set(), []
    for c in candidates:
        key = _norm_key(c["keyword"])
        if not key or key in seen:
            continue
        seen.add(key)
        intent = classify_intent(c["keyword"])
        keywords.append({
            "keyword": c["keyword"],
            "intent": intent,
            "funnel": funnel_stage(intent),
            "type": keyword_type(c["keyword"]),
            "competition": competition_proxy(c["keyword"], intent),
            "facet": facet_of(c["keyword"]),
            "source": c["source"],
            "why": c["why"],
        })

    progress(80, "Grouping keywords into pages")
    clusters = _cluster(keywords, seed)
    for kw in keywords:
        kw["cluster"] = next(cl["name"] for cl in clusters if kw["keyword"] in cl["keywords"])

    if not summary:
        by_intent = {i: sum(1 for k in keywords if k["intent"] == i) for i in
                     ("informational", "commercial", "transactional", "navigational")}
        summary = (f"{len(keywords)} keywords grouped into {len(clusters)} page targets. "
                   f"{by_intent['informational']} informational, {by_intent['commercial']} commercial, "
                   f"{by_intent['transactional']} transactional.")

    ideas = ai_ideas or [_idea(cl) for cl in clusters[:5]]
    progress(95, "Finishing the report")
    return {
        "seed": seed,
        "country": country,
        "engine": engine,
        "summary": summary,
        "metrics_note": ("Competition is a heuristic from query length and intent. This report has no "
                         "search volume or keyword difficulty; check those in a keyword data tool."),
        "keywords": keywords,
        "clusters": clusters,
        "lsi_terms": lsi_terms,
        "content_ideas": ideas,
    }


def _cluster(keywords, seed):
    """Each keyword lands in exactly one cluster; each cluster has exactly one primary keyword."""
    groups = {}
    for kw in keywords:
        groups.setdefault(kw["facet"], []).append(kw)

    clusters, used_urls = [], set()
    for facet, (name, page_type, url_tpl) in FACETS.items():
        items = groups.get(facet)
        if not items:
            continue
        primary = min(items, key=lambda k: (COMPETITION_ORDER[k["competition"]], abs(len(k["keyword"].split()) - 3)))
        if facet == "core":  # the hub page should target the seed itself when it is in the group
            primary = next((k for k in items if k["keyword"].lower() == seed.lower()), primary)
        slug = slugify(primary["keyword"])
        url = url_tpl.format(slug=slug)
        n = 2
        while url in used_urls and "{slug}" in url_tpl:
            url = url_tpl.format(slug=f"{slug}-{n}")
            n += 1
        used_urls.add(url)
        clusters.append({
            "name": name,
            "facet": facet,
            "page_type": page_type,
            "primary_keyword": primary["keyword"],
            "suggested_url": url,
            "keywords": [k["keyword"] for k in items],
        })
    clusters.sort(key=lambda c: -len(c["keywords"]))
    return clusters


def _idea(cluster):
    kw = cluster["primary_keyword"]
    cap = kw[0].upper() + kw[1:]
    title = {
        "comparison": f"{cap}: how the options compare",
        "pricing": f"{cap}: plans and pricing",
        "howto": f"{cap}: a step-by-step guide",
        "definition": f"{cap}: a plain-language explainer",
    }.get(cluster["facet"], cap)
    return {"title": title, "keyword": kw, "page_type": cluster["page_type"], "url": cluster["suggested_url"]}
