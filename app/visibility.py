"""AI search visibility.

Asks an AI assistant the questions a buyer would ask, then measures from the answers:
whether the brand is mentioned, in what position, whether its domain is cited, which
competitors appear, and which sources the answer relied on.

Mention and citation detection is plain string/domain matching, so it is deterministic and
testable. Answers from an LLM vary between runs; treat results as a sample, not a ranking.

Without an API key the module runs in demo mode: answers are simulated, flagged as such in
the result, and never presented as real model output.
"""
import hashlib
import random
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed

from .llm import LLMError
from .utils import domain_matches, host_of, normalize_domain

ANSWER_SYSTEM = (
    "You are a helpful assistant answering a user's question. Answer the way you normally would: "
    "recommend specific products or companies by name where that is useful, and keep it under 300 words."
)

DEMO_SOURCES = ["g2.com", "capterra.com", "reddit.com", "searchenginejournal.com",
                "en.wikipedia.org", "medium.com", "forbes.com", "producthunt.com"]


class Entity:
    """A brand or competitor: a display name plus the strings that count as a mention."""

    def __init__(self, name, domain=None):
        self.name = " ".join(name.split())
        self.domains = set()
        aliases = {self.name}
        d = normalize_domain(domain) if domain else None
        if not d and "." in self.name and " " not in self.name:
            d = normalize_domain(self.name)
        if d:
            self.domains.add(d)
            aliases.add(d)
            label = d.split(".")[0]
            if len(label) >= 4:
                aliases.add(label)
        self.aliases = sorted(aliases, key=len, reverse=True)
        pattern = "|".join(re.escape(a).replace(r"\ ", r"\s+") for a in self.aliases)
        self.regex = re.compile(r"(?<!\w)(?:%s)(?!\w)" % pattern, re.IGNORECASE)


def build_prompts(brand, category, competitors, limit):
    c = category.strip()
    prompts = [
        f"What is the best {c}?",
        f"Which {c} should a small business use?",
        f"What are the top {c} options for agencies?",
        f"How do I choose a {c}?",
        f"Which {c} is the most affordable?",
        f"What is a good free or low-cost {c}?",
        f"Compare popular {c} options.",
        f"Is {brand} a good {c}?",
    ]
    for comp in competitors[:3]:
        prompts.append(f"{brand} vs {comp}: which is better?")
        prompts.append(f"What are the best alternatives to {comp}?")
    seen, out = set(), []
    for p in prompts:
        if p.lower() not in seen:
            seen.add(p.lower())
            out.append(p)
    return out[:limit]


def analyze_answer(text, sources, brand, competitors):
    entities = [brand] + competitors
    first_pos, counts = {}, {}
    for e in entities:
        matches = list(e.regex.finditer(text))
        counts[e.name] = len(matches)
        if matches:
            first_pos[e.name] = matches[0].start()
    order = sorted(first_pos, key=first_pos.get)

    out_sources = []
    for s in sources:
        host = host_of(s["url"])
        if host and s["url"].lower().startswith(("http://", "https://")):
            out_sources.append({"url": s["url"], "title": s.get("title") or host, "domain": host})
    hosts = {s["domain"] for s in out_sources}

    def cited(entity):
        return any(domain_matches(h, d) for h in hosts for d in entity.domains)

    snippet = ""
    m = brand.regex.search(text)
    if m:
        snippet = text[max(0, m.start() - 120): m.end() + 200].strip()

    return {
        "brand_mentioned": counts[brand.name] > 0,
        "brand_mentions": counts[brand.name],
        "brand_rank": order.index(brand.name) + 1 if brand.name in order else None,
        "brand_cited": cited(brand),
        "competitors": {c.name: counts[c.name] for c in competitors if counts[c.name] > 0},
        "competitors_cited": [c.name for c in competitors if cited(c)],
        "sources": out_sources,
        "snippet": snippet,
    }


def _action_for(prompt):
    p = prompt.lower()
    if " vs " in p or "alternative" in p or "compare" in p:
        return "Publish a fair side-by-side comparison page and make sure it answers this question in its first paragraph."
    if any(w in p for w in ("affordable", "cost", "price", "free", "low-cost")):
        return "Make pricing public and easy to quote: a clear plans page that states what is included at each price."
    if p.startswith(("how", "what is a", "what is the")) and "best" not in p:
        return "Write a step-by-step guide that answers this question directly in the first 50 words."
    return "Get listed in the pages the assistant relied on (see the cited sources), and add a page that answers this question directly."


def aggregate(results, brand, competitors):
    ok = [r for r in results if not r.get("error")]
    unbranded = [r for r in ok if not r["branded"]]
    n = len(unbranded)

    mentioned = [r for r in unbranded if r["brand_mentioned"]]
    cited = [r for r in unbranded if r["brand_cited"]]
    ranks = [r["brand_rank"] for r in mentioned if r["brand_rank"]]

    counts = {brand.name: len(mentioned)}
    for c in competitors:
        counts[c.name] = sum(1 for r in unbranded if r["competitors"].get(c.name))
    total = sum(counts.values())
    sov = [{"name": name, "prompts": cnt, "share": (cnt / total) if total else 0.0, "is_brand": name == brand.name}
           for name, cnt in sorted(counts.items(), key=lambda kv: -kv[1])]

    domains = Counter(s["domain"] for r in ok for s in r["sources"])

    gaps = []
    for r in unbranded:
        if not r["brand_mentioned"]:
            gaps.append({
                "prompt": r["prompt"],
                "winners": sorted(r["competitors"], key=lambda k: -r["competitors"][k]),
                "sources": [s["domain"] for s in r["sources"]][:4],
                "action": _action_for(r["prompt"]),
            })

    return {
        "prompts_run": len(ok),
        "prompts_failed": len(results) - len(ok),
        "unbranded_prompts": n,
        "mention_rate": (len(mentioned) / n) if n else None,
        "citation_rate": (len(cited) / n) if n and brand.domains else None,
        "avg_position": (sum(ranks) / len(ranks)) if ranks else None,
        "share_of_voice": sov,
        "top_domains": [{"domain": d, "count": c} for d, c in domains.most_common(8)],
        "gaps": gaps,
    }


def recommendations(metrics, brand):
    recs = []
    rate = metrics["mention_rate"]
    if metrics["unbranded_prompts"] == 0:
        return ["Add questions that do not contain your brand name; branded questions always mention you and are excluded from the rates."]
    if rate is not None and rate < 0.5:
        recs.append(f"{brand.name} appears in {round(rate * 100)}% of unbranded answers. Start with the gaps below, beginning with the questions where competitors are named.")
    elif rate is not None:
        recs.append(f"{brand.name} appears in {round(rate * 100)}% of unbranded answers. Protect that by keeping the pages those answers rely on current.")
    if metrics["citation_rate"] is not None and metrics["citation_rate"] < (rate or 0):
        recs.append("Answers mention the brand without citing its site. Add clear, quotable definitions and pricing to your own pages so they become the cited source.")
    if brand.domains is not None and not brand.domains:
        recs.append("Add your domain to measure citations as well as mentions.")
    if metrics["top_domains"]:
        top = ", ".join(d["domain"] for d in metrics["top_domains"][:3])
        recs.append(f"The assistant leaned on {top}. Earning a listing, review or mention on those sites is likely to move mentions.")
    if metrics["avg_position"] and metrics["avg_position"] > 2.5:
        recs.append("When the brand is named it comes late in the answer. Lead pages with the single claim you want repeated, in one plain sentence.")
    return recs[:5]


# -- demo simulation ----------------------------------------------------------------------
def _simulate(prompt, category, brand, competitors, seed_extra=""):
    rng = random.Random(int(hashlib.sha256((prompt + brand.name + seed_extra).encode()).hexdigest(), 16))
    pool = []
    if rng.random() < 0.45 or brand.regex.search(prompt):
        pool.append(brand)
    pool += [c for c in competitors if rng.random() < 0.75]
    rng.shuffle(pool)
    lines = ["(Simulated demo answer. Add an API key to run real checks.)",
             f"Here are some options people commonly consider for {category}:"]
    for i, e in enumerate(pool, 1):
        lines.append(f"{i}. {e.name}: a frequently mentioned choice for this need.")
    if not pool:
        lines.append("There are several options; compare features, pricing and support before deciding.")
    text = "\n".join(lines)

    srcs = [{"url": f"https://{d}/", "title": d} for d in rng.sample(DEMO_SOURCES, k=rng.randint(2, 3))]
    for e in pool:
        if e.domains and rng.random() < 0.4:
            srcs.append({"url": f"https://{sorted(e.domains)[0]}/", "title": e.name})
    return text, srcs


# -- orchestration ------------------------------------------------------------------------
def run_visibility(llm, params, progress, max_prompts):
    brand = Entity(params["brand"], params.get("domain"))
    competitors = [Entity(c) for c in params.get("competitors", [])]
    category = params["category"]
    prompts = params.get("prompts") or build_prompts(brand.name, category, [c.name for c in competitors], max_prompts)
    prompts = prompts[:max_prompts]
    live = llm.live

    progress(8, "Preparing questions")

    def one(prompt):
        branded = bool(brand.regex.search(prompt))
        try:
            if live:
                resp = llm.ask(prompt, system=ANSWER_SYSTEM, max_tokens=900, web_search=True)
                text, sources = resp.text, resp.sources
            else:
                text, sources = _simulate(prompt, category, brand, competitors)
            row = analyze_answer(text, sources, brand, competitors)
            row.update({"prompt": prompt, "branded": branded, "answer": text[:4000], "simulated": not live})
            return row
        except LLMError as exc:
            return {"prompt": prompt, "branded": branded, "error": str(exc)}

    results = {}
    with ThreadPoolExecutor(max_workers=3) as pool:
        futures = {pool.submit(one, p): p for p in prompts}
        done = 0
        for fut in as_completed(futures):
            results[futures[fut]] = fut.result()
            done += 1
            progress(8 + int(80 * done / len(prompts)), f"Checked {done} of {len(prompts)} questions")
    ordered = [results[p] for p in prompts]

    if all(r.get("error") for r in ordered):
        raise LLMError(ordered[0]["error"])

    progress(92, "Summarising results")
    metrics = aggregate(ordered, brand, competitors)
    return {
        "mode": "live" if live else "demo",
        "model": llm.model if live else None,
        "web_search": bool(live and llm.web_search),
        "brand": brand.name,
        "domain": sorted(brand.domains)[0] if brand.domains else None,
        "category": category,
        "competitors": [c.name for c in competitors],
        "brand_terms": brand.aliases,
        "rival_terms": sorted({a for c in competitors for a in c.aliases}, key=len, reverse=True),
        "metrics": metrics,
        "recommendations": recommendations(metrics, brand),
        "answers": ordered,
        "note": ("Answers from AI assistants vary between runs. Treat these rates as a sample of "
                 f"{metrics['unbranded_prompts']} unbranded questions, not a fixed ranking."),
    }
