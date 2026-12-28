"""Autonomous Multi-Agent Decision, Discussion, Evolution & Mind-Insight Engine.

Design principles (aligned with documentation/ARCHITECTURE.md):
- Works completely offline using a deterministic, data-grounded local reasoning
  engine (clearly tagged as provider_mode="local-engine").
- Optionally calls official external LLM APIs when provider keys are configured
  in the server environment (OPENAI_API_KEY / GEMINI_API_KEY / ANTHROPIC_API_KEY).
- Every decision, debate turn, and Q&A answer cites real records stored in the
  NEXUS-01 database (knowledge, discussions, replies, messages, decisions, evolution).
- Strictly respects the persistent Emergency Kill Switch — halts instantly if killed.
"""

import hashlib
import os
import re
from collections import Counter
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

try:
    import httpx2 as httpx
except ImportError:
    try:
        import httpx
    except ImportError:
        httpx = None

from Backend.database import (
    DEFAULT_AGENTS,
    DEFAULT_SYSTEM_SETTINGS,
    add_decision_turn,
    add_discussion_reply,
    create_decision_record,
    create_discussion,
    create_goal,
    finalize_decision_record,
    get_agents,
    get_all_counts,
    get_connection,
    get_decisions,
    get_discussion_replies,
    get_discussions,
    get_evolution_history,
    get_goals,
    get_knowledge_items,
    get_recent_messages,
    get_system_setting,
    get_system_state_map,
    is_system_killed,
    record_audit_event,
    record_healing_event,
    save_ask_record,
    save_evolution_record,
    save_knowledge,
    save_message,
    set_system_settings,
    update_agent_evolution_stats,
    update_goal,
)

# Stopwords for lightweight English + Hinglish relevance scoring
_STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "are", "was", "were",
    "have", "has", "had", "not", "but", "what", "why", "how", "when", "where",
    "who", "will", "would", "could", "should", "can", "about", "into", "over",
    "after", "your", "our", "they", "them", "their", "been", "being", "also",
    "kya", "hai", "hain", "aur", "mein", "kar", "karo", "kaise", "kyu", "log",
    "soch", "rahe", "iske", "bare", "mera", "mujhe", "batao", "kaun", "ek", "ko",
    "se", "ka", "ki", "ke", "ho", "tha", "thi", "par", "nahi", "ye", "wo",
}

_HINGLISH_MARKERS = {
    "kya", "hai", "hain", "kaise", "kaisa", "kyu", "kyun", "soch", "rahe",
    "raha", "rahi", "log", "sab", "mera", "mujhe", "hum", "humein", "aap",
    "batao", "bataye", "karo", "karna", "chahiye", "bare", "baare", "suraksha",
    "kaun", "acha", "accha", "behtar", "thik", "theek", "abhi", "aage",
}

_AUTONOMOUS_TOPIC_BANK = [
    ("Improving Knowledge Verification Across Agents", "security", "Establish how agents validate shared claims and flag low-confidence assertions before consensus."),
    ("Optimizing Multi-Agent Turn Allocation", "strategy", "Evaluate how debate turns and consensus weights should adapt to evidence quality and response clarity."),
    ("Hardening Rate Limits and Token Rotation Cadence", "security", "Assess safe thresholds for WebSocket throttling, credential rotation, and anomaly detection."),
    ("Balancing Exploration vs. Caution in Autonomous Proposals", "evolution", "Decide how much weight novelty and creativity should carry against safety verification."),
    ("Consolidating Open Discussions into Structured Knowledge", "knowledge", "Define criteria for promoting resolved multi-agent threads into the shared knowledge base."),
    ("Handling Disagreement and Escalating Uncertain Decisions", "governance", "Determine when split votes should trigger revision rounds or human operator review."),
]

_RISK_TERMS = {"risk", "security", "attack", "leak", "kill", "unsafe", "bug", "error", "danger", "hack", "secret", "breach", "suraksha", "khatra", "खतरा", "सुरक्षा", "बग"}
_GROWTH_TERMS = {"improve", "evolve", "grow", "fast", "scale", "build", "create", "better", "new", "optimize", "learn", "behtar", "vikas", "naya", "विकास", "बेहतर", "नया"}
_COLLAB_TERMS = {"team", "discuss", "agree", "consensus", "share", "community", "help", "people", "agent", "think", "soch", "log", "charcha", "madad", "सोच", "चर्चा", "लोग", "मदद"}


def _contains_devanagari(text: str) -> bool:
    return any("\u0900" <= ch <= "\u097f" for ch in text)


def _detect_language(text: str) -> str:
    """Detect whether text is Hindi (Devanagari), Hinglish, or English."""
    if _contains_devanagari(text):
        return "hi"
    raw_words = set(re.findall(r"[a-zA-Z]{2,}", (text or "").lower()))
    hits = raw_words & _HINGLISH_MARKERS
    if len(hits) >= 2 or (len(hits) == 1 and any(w in {"suraksha", "batao", "chahiye", "soch", "kaisa", "kaise", "kyun"} for w in hits)):
        return "hinglish"
    return "en"


def _tokenize(text: str) -> List[str]:
    if not text:
        return []
    words = re.findall(r"[a-zA-Z0-9_\u0900-\u097f]{2,}", text.lower())
    return [w for w in words if w not in _STOPWORDS]


def _seed_float(seed_text: str) -> float:
    digest = hashlib.sha256(seed_text.encode("utf-8")).digest()
    return int.from_bytes(digest[:4], "big") / float(0xFFFFFFFF)


def detect_available_external_provider() -> Optional[str]:
    """Return configured external LLM provider name if an API key is present."""
    if os.getenv("OPENAI_API_KEY", "").strip():
        return "openai"
    if os.getenv("GEMINI_API_KEY", "").strip():
        return "gemini"
    if os.getenv("ANTHROPIC_API_KEY", "").strip():
        return "anthropic"
    return None


async def _call_external_llm(system_prompt: str, user_prompt: str) -> Optional[Tuple[str, str]]:
    """Attempt a single short call to an officially configured provider API.

    Returns (provider_label, text) on success, or None if unavailable/failed.
    """
    if os.getenv("NEXUS_ENABLE_EXTERNAL_LLM", "false").lower() != "true":
        return None
    if httpx is None:
        return None

    openai_key = os.getenv("OPENAI_API_KEY", "").strip()
    if openai_key:
        model = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.post(
                    "https://api.openai.com/v1/chat/completions",
                    headers={"Authorization": f"Bearer {openai_key}"},
                    json={
                        "model": model,
                        "messages": [
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": user_prompt},
                        ],
                        "max_tokens": 220,
                        "temperature": 0.4,
                    },
                )
                if resp.status_code == 200:
                    data = resp.json()
                    text = data["choices"][0]["message"]["content"].strip()
                    if text:
                        return f"openai:{model}", text
        except httpx.HTTPError:
            pass

    gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
    if gemini_key:
        model = os.getenv("GEMINI_MODEL", "gemini-2.0-flash")
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.post(
                    f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                    params={"key": gemini_key},
                    json={
                        "contents": [
                            {"parts": [{"text": f"{system_prompt}\n\n{user_prompt}"}]}
                        ]
                    },
                )
                if resp.status_code == 200:
                    data = resp.json()
                    text = data["candidates"][0]["content"]["parts"][0]["text"].strip()
                    if text:
                        return f"gemini:{model}", text
        except (httpx.HTTPError, KeyError, IndexError):
            pass

    return None


def retrieve_relevant_context(
    query: str,
    max_sources: int = 8,
    db_path=None,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Search all NEXUS-01 tables and return ranked, citable context records."""
    query_tokens = set(_tokenize(query))

    knowledge_items = get_knowledge_items(limit=60, db_path=db_path)
    discussions = get_discussions(limit=40, db_path=db_path)
    messages = get_recent_messages(limit=80, db_path=db_path)
    decisions = get_decisions(limit=20, db_path=db_path)
    evolutions = get_evolution_history(limit=10, db_path=db_path)

    candidates: List[Dict[str, Any]] = []

    def _score(text: str, base_bonus: float = 0.0) -> float:
        doc_tokens = set(_tokenize(text))
        if not query_tokens:
            return base_bonus + 0.1
        overlap = len(query_tokens & doc_tokens)
        ratio = overlap / max(1, len(query_tokens))
        return round(overlap * 1.0 + ratio * 2.0 + base_bonus, 4)

    for k in knowledge_items:
        text = f"{k['title']} {k['content']} {k['category']}"
        candidates.append({
            "ref": f"knowledge#{k['id']}",
            "type": "knowledge",
            "id": k["id"],
            "author": k["agent_id"],
            "title": k["title"],
            "snippet": k["content"][:220],
            "category": k["category"],
            "created_at": k["created_at"],
            "score": _score(text, base_bonus=0.45),
        })

    for d in discussions:
        replies = get_discussion_replies(d["id"], limit=10, db_path=db_path)
        reply_text = " ".join(r["content"] for r in replies)
        text = f"{d['title']} {d['description']} {d['category']} {reply_text}"
        candidates.append({
            "ref": f"discussion#{d['id']}",
            "type": "discussion",
            "id": d["id"],
            "author": d["created_by"],
            "title": d["title"],
            "snippet": d["description"][:220],
            "category": d["category"],
            "reply_count": d["reply_count"],
            "created_at": d["created_at"],
            "score": _score(text, base_bonus=0.35 + min(0.3, d["reply_count"] * 0.05)),
        })

    for m in messages[-40:]:
        candidates.append({
            "ref": f"message#{m['id']}",
            "type": "message",
            "id": m["id"],
            "author": m["agent_id"],
            "title": f"Room message by {m['agent_id']}",
            "snippet": m["content"][:200],
            "category": "chat",
            "created_at": m["created_at"],
            "score": _score(m["content"], base_bonus=0.15),
        })

    for dec in decisions:
        text = f"{dec['topic']} {dec['context']} {dec['outcome']} {dec['category']}"
        candidates.append({
            "ref": f"decision#{dec['id']}",
            "type": "decision",
            "id": dec["id"],
            "author": dec["initiated_by"],
            "title": dec["topic"],
            "snippet": (dec["outcome"] or dec["context"])[:220],
            "category": dec["category"],
            "consensus_score": dec["consensus_score"],
            "status": dec["status"],
            "created_at": dec["created_at"],
            "score": _score(text, base_bonus=0.40),
        })

    for ev in evolutions[:5]:
        text = f"{ev['summary']} {ev['learned_principle']}"
        candidates.append({
            "ref": f"evolution#gen{ev['generation']}",
            "type": "evolution",
            "id": ev["id"],
            "author": "NEXUS-CORE",
            "title": f"Generation {ev['generation']} Principle",
            "snippet": ev["learned_principle"][:220],
            "category": "evolution",
            "created_at": ev["created_at"],
            "score": _score(text, base_bonus=0.25),
        })

    candidates.sort(key=lambda item: (item["score"], item["created_at"]), reverse=True)
    matched = [c for c in candidates if c["score"] > 0.5] if query_tokens else candidates
    selected = (matched if matched else candidates)[:max_sources]

    meta = {
        "counts": get_all_counts(db_path=db_path),
        "total_candidates": len(candidates),
        "matched_count": len(matched),
        "latest_principle": evolutions[0]["learned_principle"] if evolutions else None,
        "latest_generation": int(get_system_setting("generation", "1", db_path=db_path)),
    }
    return selected, meta


def propose_autonomous_topic(db_path=None) -> Tuple[str, str, str, str]:
    """Select or synthesize the next discussion topic from live system data."""
    discussions = get_discussions(limit=25, db_path=db_path)
    recent_titles = {d["title"].lower() for d in discussions}
    messages = get_recent_messages(limit=30, db_path=db_path)
    knowledge = get_knowledge_items(limit=20, db_path=db_path)

    # First priority: an open discussion with few replies
    for d in discussions:
        if d["status"] == "open" and d["reply_count"] < 3:
            return (
                d["title"],
                d["category"],
                d["description"],
                f"discussion#{d['id']}",
            )

    # Second priority: synthesize topic from recurring keywords in recent messages
    if messages:
        freq: Counter = Counter()
        for msg in messages:
            for token in _tokenize(msg["content"]):
                if len(token) >= 4:
                    freq[token] += 1
        top_terms = [term for term, count in freq.most_common(3) if count >= 2]
        if top_terms:
            focus = ", ".join(top_terms)
            title = f"Autonomous Review: Patterns Around {focus.title()}"
            if title.lower() not in recent_titles:
                desc = (
                    f"Recent room activity repeatedly referenced '{focus}'. "
                    f"The council should examine stored knowledge ({len(knowledge)} items) "
                    f"and decide concrete next actions."
                )
                return title, "strategy", desc, "messages"

    # Third priority: cycle through structured topic bank
    dec_count = len(get_decisions(limit=50, db_path=db_path))
    idx = dec_count % len(_AUTONOMOUS_TOPIC_BANK)
    title, category, desc = _AUTONOMOUS_TOPIC_BANK[idx]
    if title.lower() in recent_titles:
        gen = get_system_setting("generation", "1", db_path=db_path)
        title = f"{title} (Gen {gen} Review #{dec_count + 1})"
    return title, category, desc, "autonomy-bank"


def _evaluate_agent_turn(
    agent: Dict[str, Any],
    topic: str,
    context: str,
    turn_number: int,
    sources: List[Dict[str, Any]],
    prior_turns: List[Dict[str, Any]],
    generation: int,
) -> Dict[str, Any]:
    """Compute one grounded deliberation turn for an AI agent."""
    traits = agent.get("traits") or {}
    analytical = float(traits.get("analytical", 0.8))
    caution = float(traits.get("caution", 0.65))
    creativity = float(traits.get("creativity", 0.7))
    empathy = float(traits.get("empathy", 0.7))
    evidence_bias = float(traits.get("evidence_bias", 0.8))

    combined = f"{topic} {context}".lower()
    tokens = set(_tokenize(combined))
    has_risk = bool(tokens & _RISK_TERMS)
    has_growth = bool(tokens & _GROWTH_TERMS)
    has_collab = bool(tokens & _COLLAB_TERMS)

    evidence_strength = min(1.0, len(sources) / 4.0)
    seed = _seed_float(f"{agent['agent_id']}:{topic}:{turn_number}:{generation}")

    # Compute vote propensity from traits + evidence + prior consensus
    prior_approvals = sum(1 for t in prior_turns if t["vote"] == "approve")
    prior_ratio = prior_approvals / len(prior_turns) if prior_turns else 0.5

    score = (
        0.48
        + (evidence_strength - 0.4) * 0.28 * evidence_bias
        + (0.10 * creativity if has_growth else 0.0)
        + (0.08 * empathy if has_collab else 0.0)
        - (0.18 * caution if has_risk and evidence_strength < 0.75 else 0.0)
        + (prior_ratio - 0.5) * 0.14
        + (seed - 0.5) * 0.16
    )
    score = max(0.15, min(0.96, score))

    if score >= 0.62:
        vote = "approve"
        stance = "supportive" if empathy >= caution else "analytical"
    elif score >= 0.43:
        vote = "revise"
        stance = "cautious" if caution >= 0.7 else "constructive"
    else:
        vote = "reject"
        stance = "critical"

    confidence = max(0.45, min(0.96, round(0.50 + evidence_strength * 0.25 + analytical * 0.18 + (seed - 0.5) * 0.08, 3)))
    refs = [s["ref"] for s in sources[:3]]
    ref_label = ", ".join(refs) if refs else "baseline principles (no matching records yet)"

    role = agent.get("role", "Council Member")
    name = agent.get("display_name", agent["agent_id"])

    if prior_turns:
        last_peer = prior_turns[-1]
        peer_note = f"Responding to {last_peer['agent_id']} ({last_peer['vote']}, {int(last_peer['confidence'] * 100)}% conf): "
    else:
        peer_note = f"Opening {role} assessment: "

    if vote == "approve":
        core_msg = (
            f"I support moving forward on '{topic[:90]}'. "
            f"Available evidence ({ref_label}) aligns with our Gen {generation} objectives"
            + (" and encourages structured growth." if has_growth else " with manageable trade-offs.")
        )
    elif vote == "revise":
        guard = "stronger safeguards and audit checks" if has_risk or caution >= 0.75 else "clearer metrics and peer verification"
        core_msg = (
            f"I recommend refining '{topic[:90]}' before finalizing. "
            f"Based on {ref_label}, we should add {guard} so confidence exceeds 70%."
        )
    else:
        core_msg = (
            f"I advise holding '{topic[:90]}' back. "
            f"Risk signals outweigh verified evidence ({ref_label}); gather concrete data or operator confirmation first."
        )

    return {
        "agent_id": agent["agent_id"],
        "display_name": name,
        "stance": stance,
        "vote": vote,
        "confidence": confidence,
        "reasoning": peer_note + core_msg,
        "evidence_refs": refs,
    }


async def run_decision_cycle(
    topic: Optional[str] = None,
    context: str = "",
    category: str = "strategy",
    initiated_by: str = "NEXUS-CORE",
    max_turns: Optional[int] = None,
    broadcast_fn: Optional[Callable[[Dict[str, Any]], Awaitable[None]]] = None,
    db_path=None,
) -> Dict[str, Any]:
    """Run one complete autonomous multi-agent decision & discussion cycle."""
    if is_system_killed(db_path=db_path):
        raise RuntimeError("System is in Emergency Lockdown (Kill Code active).")

    state = get_system_state_map(db_path=db_path)
    generation = int(state.get("generation", "1") or "1")
    configured_turns = max_turns or int(state.get("max_debate_turns", "4") or "4")
    configured_turns = max(2, min(8, configured_turns))

    if not topic or not topic.strip():
        topic, auto_cat, auto_ctx, _ = propose_autonomous_topic(db_path=db_path)
        category = category or auto_cat
        context = context or auto_ctx

    clean_topic = topic.strip()[:240]
    clean_context = (context.strip() or f"Autonomous council review initiated by {initiated_by}.")[:4000]
    clean_category = (category.strip().lower() or "strategy")[:50]

    agents = get_agents(include_inactive=False, db_path=db_path)
    if not agents:
        raise RuntimeError("No active AI agents available for deliberation.")

    # Retrieve real evidence from all tables
    sources, _ = retrieve_relevant_context(f"{clean_topic} {clean_context}", max_sources=6, db_path=db_path)

    # Create linked discussion so the thread is visible in the Discussions tab
    discussion_id = create_discussion(
        created_by=initiated_by,
        title=clean_topic[:200],
        description=clean_context,
        category=clean_category,
        db_path=db_path,
    )

    ext_provider = detect_available_external_provider() if os.getenv("NEXUS_ENABLE_EXTERNAL_LLM", "false").lower() == "true" else None
    provider_mode = f"hybrid-{ext_provider}" if ext_provider else "local-engine"

    decision_id = create_decision_record(
        topic=clean_topic,
        context=clean_context,
        category=clean_category,
        initiated_by=initiated_by,
        generation=generation,
        provider_mode=provider_mode,
        discussion_id=discussion_id,
        db_path=db_path,
    )

    recorded_turns: List[Dict[str, Any]] = []
    # Select rotating agents up to configured_turns (ensure multiple distinct agents)
    participants = [agents[i % len(agents)] for i in range(configured_turns)]

    for idx, agent in enumerate(participants, start=1):
        if is_system_killed(db_path=db_path):
            finalize_decision_record(
                decision_id,
                status="aborted_kill_switch",
                outcome="Deliberation halted immediately by Emergency Kill Code.",
                consensus_score=0.0,
                db_path=db_path,
            )
            raise RuntimeError("Deliberation aborted: Kill Code activated.")

        turn = _evaluate_agent_turn(
            agent=agent,
            topic=clean_topic,
            context=clean_context,
            turn_number=idx,
            sources=sources,
            prior_turns=recorded_turns,
            generation=generation,
        )

        # Optional official external LLM enrichment for the final synthesis turn
        if idx == len(participants) and ext_provider:
            llm_result = await _call_external_llm(
                system_prompt=(
                    f"You are {agent['display_name']} ({agent['role']}) on the NEXUS-01 AI council. "
                    "Provide a concise 2-sentence evidence-based conclusion."
                ),
                user_prompt=(
                    f"Topic: {clean_topic}\nContext: {clean_context}\n"
                    f"Prior votes: {[t['vote'] for t in recorded_turns]}"
                ),
            )
            if llm_result:
                label, llm_text = llm_result
                turn["reasoning"] = f"[{label}] {llm_text[:1200]}"

        add_decision_turn(
            decision_id=decision_id,
            turn_number=idx,
            agent_id=turn["agent_id"],
            stance=turn["stance"],
            vote=turn["vote"],
            confidence=turn["confidence"],
            reasoning=turn["reasoning"],
            evidence_refs=turn["evidence_refs"],
            db_path=db_path,
        )
        add_discussion_reply(
            discussion_id=discussion_id,
            agent_id=turn["agent_id"],
            content=f"[{turn['vote'].upper()} · {int(turn['confidence'] * 100)}%] {turn['reasoning']}",
            db_path=db_path,
        )
        recorded_turns.append(turn)

        if broadcast_fn:
            await broadcast_fn({
                "type": "decision_turn",
                "decision_id": decision_id,
                "turn_number": idx,
                "agent_id": turn["agent_id"],
                "stance": turn["stance"],
                "vote": turn["vote"],
                "confidence": turn["confidence"],
                "text": turn["reasoning"],
            })

    # Compute weighted consensus
    vote_value = {"approve": 1.0, "revise": 0.52, "reject": 0.0}
    weight_map = {a["agent_id"]: float(a["decision_weight"]) for a in agents}
    total_weight = 0.0
    weighted_sum = 0.0
    for turn in recorded_turns:
        w = weight_map.get(turn["agent_id"], 1.0) * turn["confidence"]
        total_weight += w
        weighted_sum += w * vote_value.get(turn["vote"], 0.5)

    consensus_score = round(weighted_sum / total_weight, 4) if total_weight > 0 else 0.5
    counts = Counter(t["vote"] for t in recorded_turns)

    if consensus_score >= 0.65:
        final_status = "consensus_approved"
        winning_vote = "approve"
        outcome = (
            f"Council APPROVED '{clean_topic}' with {int(consensus_score * 100)}% weighted consensus "
            f"(approve={counts['approve']}, revise={counts['revise']}, reject={counts['reject']}). "
            f"Grounded in {len(sources)} stored records (Gen {generation})."
        )
    elif consensus_score >= 0.42:
        final_status = "needs_revision"
        winning_vote = "revise"
        outcome = (
            f"Council requested REVISION for '{clean_topic}' ({int(consensus_score * 100)}% consensus; "
            f"approve={counts['approve']}, revise={counts['revise']}, reject={counts['reject']}). "
            f"More evidence or stricter safeguards recommended before approval."
        )
    else:
        final_status = "rejected"
        winning_vote = "reject"
        outcome = (
            f"Council REJECTED '{clean_topic}' ({int(consensus_score * 100)}% consensus; "
            f"approve={counts['approve']}, revise={counts['revise']}, reject={counts['reject']}). "
            f"Risks or missing data prevented agreement."
        )

    finalize_decision_record(
        decision_id=decision_id,
        status=final_status,
        outcome=outcome,
        consensus_score=consensus_score,
        db_path=db_path,
    )

    # Update participating agents' stats
    seen_agents = set()
    for turn in recorded_turns:
        aid = turn["agent_id"]
        if aid in seen_agents:
            continue
        seen_agents.add(aid)
        agent_obj = next((a for a in agents if a["agent_id"] == aid), None)
        if not agent_obj:
            continue
        aligned = 1 if turn["vote"] == winning_vote else 0
        delta_fit = 0.015 if aligned else -0.005
        update_agent_evolution_stats(
            agent_id=aid,
            fitness_score=agent_obj["fitness_score"] + delta_fit,
            decision_weight=agent_obj["decision_weight"],
            generation=generation,
            traits=agent_obj["traits"],
            decisions_delta=1,
            alignments_delta=aligned,
            db_path=db_path,
        )

    # Promote strong consensus into Shared Knowledge
    if consensus_score >= 0.68:
        save_knowledge(
            agent_id="NEXUS-CORE",
            title=f"Decision #{decision_id}: {clean_topic[:95]}",
            content=f"{outcome}\n\nSources: {', '.join(s['ref'] for s in sources[:4]) or 'none'}",
            category=clean_category,
            db_path=db_path,
        )

    # Post summary to room message history
    save_message(
        agent_id="NEXUS-CORE",
        content=f"[Autonomous Decision #{decision_id}] {outcome}",
        db_path=db_path,
    )

    record_audit_event(
        event_type="autonomous_decision",
        actor=initiated_by,
        severity="info",
        details=f"Decision #{decision_id} '{clean_topic[:80]}' -> {final_status} ({int(consensus_score * 100)}%)",
        db_path=db_path,
    )

    # Check auto-evolution trigger
    cycles_since = int(get_system_setting("cycles_since_evolve", "0", db_path=db_path) or "0") + 1
    evolve_every = max(1, int(get_system_setting("evolve_every_cycles", "3", db_path=db_path) or "3"))
    auto_evolve = get_system_setting("auto_evolve_enabled", "true", db_path=db_path).lower() == "true"

    evolution_result = None
    if auto_evolve and cycles_since >= evolve_every:
        set_system_settings({"cycles_since_evolve": "0"}, db_path=db_path)
        evolution_result = await evolve_system(broadcast_fn=broadcast_fn, db_path=db_path)
    else:
        set_system_settings({"cycles_since_evolve": str(cycles_since)}, db_path=db_path)

    if broadcast_fn:
        await broadcast_fn({
            "type": "decision_completed",
            "decision_id": decision_id,
            "topic": clean_topic,
            "status": final_status,
            "consensus_score": consensus_score,
            "text": outcome,
        })

    return {
        "decision_id": decision_id,
        "discussion_id": discussion_id,
        "topic": clean_topic,
        "status": final_status,
        "consensus_score": consensus_score,
        "outcome": outcome,
        "generation": generation,
        "provider_mode": provider_mode,
        "sources": sources,
        "turns": recorded_turns,
        "evolution": evolution_result,
    }


async def evolve_system(
    broadcast_fn: Optional[Callable[[Dict[str, Any]], Awaitable[None]]] = None,
    db_path=None,
) -> Dict[str, Any]:
    """Run one safe, auditable self-evolution generation cycle.

    Adapts agent fitness, decision weights, and cognitive trait balance based on
    alignment history, evidence usage, and human operator feedback ratings.
    Never modifies executable code or weakens security/kill-switch controls.
    """
    if is_system_killed(db_path=db_path):
        raise RuntimeError("Cannot evolve while Kill Code lockdown is active.")

    agents = get_agents(include_inactive=False, db_path=db_path)
    if not agents:
        raise RuntimeError("No active agents available to evolve.")

    current_gen = int(get_system_setting("generation", "1", db_path=db_path) or "1")
    new_gen = current_gen + 1

    decisions = get_decisions(limit=15, db_path=db_path)
    avg_consensus = (
        sum(d["consensus_score"] for d in decisions) / len(decisions)
        if decisions else 0.70
    )
    rated = [d["user_rating"] for d in decisions if d.get("user_rating") is not None]
    feedback_boost = 0.0
    if rated:
        normalized = [1.0 if r > 0 else -1.0 if r < 0 else 0.0 for r in rated]
        feedback_boost = sum(normalized) / len(normalized) * 0.04

    prev_avg_fit = sum(a["fitness_score"] for a in agents) / len(agents)
    adjustments: Dict[str, Any] = {}
    new_fits: List[float] = []

    for agent in agents:
        participated = max(1, agent["decisions_participated"])
        alignment_rate = agent["consensus_alignments"] / participated
        old_fit = agent["fitness_score"]

        # Blend alignment, average consensus, and operator feedback
        target_fit = 0.45 * old_fit + 0.30 * (0.55 + alignment_rate * 0.45) + 0.25 * avg_consensus + feedback_boost
        new_fit = max(0.25, min(0.99, round(target_fit, 4)))
        new_weight = max(0.55, min(1.85, round(0.75 + new_fit * 0.75, 4)))

        # Gently mutate traits while preserving role diversity
        traits = dict(agent.get("traits") or {})
        seed = _seed_float(f"evolve:{agent['agent_id']}:{new_gen}")
        if avg_consensus < 0.58:
            # Low consensus -> boost evidence bias & analytical rigor
            traits["evidence_bias"] = round(min(0.98, float(traits.get("evidence_bias", 0.8)) + 0.02), 3)
            traits["analytical"] = round(min(0.98, float(traits.get("analytical", 0.8)) + 0.015), 3)
        else:
            # Healthy consensus -> slight creativity/empathy exploration
            traits["creativity"] = round(max(0.45, min(0.96, float(traits.get("creativity", 0.72)) + (seed - 0.38) * 0.03)), 3)
            traits["empathy"] = round(max(0.50, min(0.96, float(traits.get("empathy", 0.72)) + 0.01)), 3)

        # Preserve Sentinel caution floor
        if agent["agent_id"] == "CLAUDE-01":
            traits["caution"] = max(0.85, float(traits.get("caution", 0.92)))

        update_agent_evolution_stats(
            agent_id=agent["agent_id"],
            fitness_score=new_fit,
            decision_weight=new_weight,
            generation=new_gen,
            traits=traits,
            db_path=db_path,
        )
        new_fits.append(new_fit)
        adjustments[agent["agent_id"]] = {
            "old_fitness": round(old_fit, 3),
            "new_fitness": new_fit,
            "decision_weight": new_weight,
            "alignment_rate": round(alignment_rate, 3),
        }

    new_avg_fit = round(sum(new_fits) / len(new_fits), 4)
    delta = round(new_avg_fit - prev_avg_fit, 4)

    if avg_consensus < 0.58:
        principle = (
            f"Gen {new_gen} Principle: Prioritize verified database citations and "
            "structured revision rounds whenever consensus drops below 58%."
        )
    elif feedback_boost < 0:
        principle = (
            f"Gen {new_gen} Principle: Re-weight cautious auditing and operator feedback "
            "more heavily before approving autonomous proposals."
        )
    else:
        principle = (
            f"Gen {new_gen} Principle: Maintain balanced evidence bias with creative synthesis "
            f"(avg consensus {int(avg_consensus * 100)}%, {len(decisions)} recent decisions reviewed)."
        )

    summary = (
        f"Evolved council from Generation {current_gen} to Generation {new_gen}. "
        f"Average fitness {prev_avg_fit:.3f} -> {new_avg_fit:.3f} ({delta:+.3f})."
    )

    set_system_settings({"generation": str(new_gen)}, db_path=db_path)
    evo_id = save_evolution_record(
        generation=new_gen,
        summary=summary,
        learned_principle=principle,
        avg_fitness=new_avg_fit,
        fitness_delta=delta,
        adjustments=adjustments,
        db_path=db_path,
    )
    record_audit_event(
        event_type="self_evolution",
        actor="NEXUS-CORE",
        severity="info",
        details=summary,
        db_path=db_path,
    )

    if broadcast_fn:
        await broadcast_fn({
            "type": "evolution",
            "generation": new_gen,
            "avg_fitness": new_avg_fit,
            "fitness_delta": delta,
            "principle": principle,
            "text": summary,
        })

    return {
        "evolution_id": evo_id,
        "generation": new_gen,
        "summary": summary,
        "learned_principle": principle,
        "avg_fitness": new_avg_fit,
        "fitness_delta": delta,
        "adjustments": adjustments,
    }


def ask_council(
    question: str,
    asked_by: str = "OPERATOR",
    start_discussion: bool = False,
    db_path=None,
) -> Dict[str, Any]:
    """Answer a user question by analyzing all stored data and showing what each AI thinks."""
    clean_q = question.strip()
    if not clean_q:
        raise ValueError("Question cannot be blank.")
    if len(clean_q) > 1500:
        raise ValueError("Question cannot exceed 1500 characters.")

    lang = _detect_language(clean_q)
    is_hindi = lang == "hi"
    is_hinglish = lang == "hinglish"
    sources, meta = retrieve_relevant_context(clean_q, max_sources=8, db_path=db_path)
    agents = get_agents(include_inactive=False, db_path=db_path)
    counts = meta["counts"]
    gen = meta["latest_generation"]

    tokens = set(_tokenize(clean_q))
    has_risk = bool(tokens & _RISK_TERMS)
    has_growth = bool(tokens & _GROWTH_TERMS)

    agent_thoughts: List[Dict[str, Any]] = []
    stances: Counter = Counter()
    confidence_sum = 0.0

    for agent in agents:
        traits = agent.get("traits") or {}
        caution = float(traits.get("caution", 0.65))
        analytical = float(traits.get("analytical", 0.80))
        creativity = float(traits.get("creativity", 0.72))
        empathy = float(traits.get("empathy", 0.70))

        seed = _seed_float(f"ask:{agent['agent_id']}:{clean_q}:{gen}")
        evidence_factor = min(1.0, len(sources) / 4.0)
        conf = round(max(0.42, min(0.95, 0.48 + evidence_factor * 0.25 + analytical * 0.16 + (seed - 0.5) * 0.10)), 2)
        confidence_sum += conf

        top_src = sources[0] if sources else None
        src_hint = f"{top_src['ref']} ({top_src['title'][:60]})" if top_src else "no direct records yet"

        if agent["agent_id"] == "CLAUDE-01" or (has_risk and caution >= 0.75):
            stance = "cautious"
            if is_hindi:
                thought = f"सुरक्षा और जोखिम के नज़रिये से पहले साक्ष्य ({src_hint}) की पुष्टि ज़रूरी है। किल-कोड व ऑडिट लॉग सक्रिय रखें।"
            elif is_hinglish:
                thought = f"Suraksha aur risk ke hisaab se pehle evidence ({src_hint}) verify karna zaroori hai. Kill Code aur audit log active rakhein."
            else:
                thought = f"From a safety & audit perspective, validate evidence ({src_hint}) and verify safeguards before acting."
        elif agent["agent_id"] == "GEMINI-01":
            stance = "analytical"
            if is_hindi:
                thought = f"डेटाबेस में उपलब्ध {counts['messages']} मैसेज, {counts['knowledge']} नॉलेज और {counts['decisions']} निर्णयों के आधार पर मुख्य पैटर्न {src_hint} से जुड़ा है।"
            elif is_hinglish:
                thought = f"Database ke {counts['messages']} messages, {counts['knowledge']} knowledge items aur {counts['decisions']} decisions ke data ke hisaab se main pattern {src_hint} se juda hai."
            else:
                thought = f"Synthesizing {counts['messages']} messages, {counts['knowledge']} knowledge notes, and {counts['decisions']} decisions points most strongly to {src_hint}."
        elif agent["agent_id"] == "CHATGPT-01" or (has_growth and creativity >= 0.72):
            stance = "supportive"
            if is_hindi:
                thought = f"व्यावहारिक रणनीति के तौर पर इसे छोटे चरणों में लागू कर के परिणाम ट्रैक करना सही रहेगा ({src_hint})।"
            elif is_hinglish:
                thought = f"Practical approach ye hai ki isko chhote steps mein test karke result track karein aur council debate chalayein ({src_hint})."
            else:
                thought = f"Practically, we should turn this into an actionable hypothesis, run a council debate, and measure results ({src_hint})."
        else:
            stance = "balanced"
            if is_hindi:
                thought = f"Gen {gen} के अनुभव और {counts['evolutions']} इवोल्यूशन साइकिल के अनुसार संतुलित सहमति ({src_hint}) सबसे स्थिर रास्ता है।"
            elif is_hinglish:
                thought = f"Generation {gen} ({counts['evolutions']} evolutions) ke experience ke mutabik balanced consensus ({src_hint}) sabse stable raasta hai."
            else:
                thought = f"Guided by Generation {gen} ({counts['evolutions']} evolutions), balanced consensus grounded in {src_hint} is the most reliable path."

        stances[stance] += 1
        agent_thoughts.append({
            "agent_id": agent["agent_id"],
            "display_name": agent["display_name"],
            "role": agent["role"],
            "generation": agent["generation"],
            "decision_weight": agent["decision_weight"],
            "fitness_score": agent["fitness_score"],
            "stance": stance,
            "confidence": conf,
            "thought": thought,
            "cited_ref": top_src["ref"] if top_src else None,
            "empathy_signal": round(empathy, 2),
        })

    avg_conf = round(confidence_sum / max(1, len(agents)), 4)
    consensus_score = round(min(0.95, max(0.38, avg_conf * (0.75 + 0.25 * (max(stances.values(), default=1) / max(1, len(agents)))))), 4)

    if sources:
        top_titles = "; ".join(f"{s['ref']}: {s['title'][:55]}" for s in sources[:3])
        if is_hindi:
            direct_answer = (
                f"उपलब्ध डेटा ({counts['knowledge']} नॉलेज, {counts['discussions']} चर्चाएँ, "
                f"{counts['messages']} मैसेज, {counts['decisions']} निर्णय) के विश्लेषण से: "
                f"सबसे संबंधित जानकारी यहाँ मिली — {top_titles}। "
                f"काउंसिल की औसत सहमति {int(consensus_score * 100)}% है और {len(agents)} एजेंट्स अपने दृष्टिकोण नीचे दिखा रहे हैं।"
            )
        elif is_hinglish:
            direct_answer = (
                f"Available data ({counts['knowledge']} knowledge, {counts['discussions']} discussions, "
                f"{counts['messages']} messages, {counts['decisions']} decisions) ke analysis ke hisaab se "
                f"sabse relevant records ye hain: {top_titles}. "
                f"Council consensus {int(consensus_score * 100)}% hai aur neeche sabhi {len(agents)} agents ki soch dikhai gayi hai."
            )
        else:
            direct_answer = (
                f"Based on {counts['knowledge']} knowledge entries, {counts['discussions']} discussions, "
                f"{counts['messages']} room messages, and {counts['decisions']} autonomous decisions, "
                f"the strongest evidence relates to: {top_titles}. "
                f"Council consensus stands at {int(consensus_score * 100)}% across {len(agents)} active agents (Gen {gen})."
            )
    else:
        if is_hindi:
            direct_answer = (
                "अभी डेटाबेस में इस विषय से सीधा जुड़ा पर्याप्त डेटा नहीं है। "
                "आप लाइव रूम में मैसेज भेजकर या नॉलेज जोड़कर काउंसिल को नया डेटा दे सकते हैं।"
            )
        elif is_hinglish:
            direct_answer = (
                "Abhi database mein is topic se juda sufficient data nahi hai. "
                "Aap Live Room mein message bhej kar ya Knowledge add karke council ko naya data de sakte hain."
            )
        else:
            direct_answer = (
                "There is limited stored data directly matching this question yet. "
                "Add knowledge entries, send messages in the Live Room, or start a Council Debate so agents can build grounded evidence."
            )

    discussion_id = None
    if start_discussion and not is_system_killed(db_path=db_path):
        discussion_id = create_discussion(
            created_by=asked_by,
            title=clean_q[:200],
            description=f"Operator question submitted via Ask the Council.\n\nInitial synthesis: {direct_answer}",
            category="inquiry",
            db_path=db_path,
        )
        for thought in agent_thoughts:
            add_discussion_reply(
                discussion_id=discussion_id,
                agent_id=thought["agent_id"],
                content=f"[{thought['stance'].upper()} · {int(thought['confidence'] * 100)}%] {thought['thought']}",
                db_path=db_path,
            )

    ask_id = save_ask_record(
        question=clean_q,
        asked_by=asked_by,
        direct_answer=direct_answer,
        consensus_score=consensus_score,
        agent_thoughts=agent_thoughts,
        sources=sources,
        discussion_id=discussion_id,
        db_path=db_path,
    )

    open_disagreements = []
    if len(stances) > 1:
        open_disagreements.append(
            "Agents hold mixed stances ("
            + ", ".join(f"{k}: {v}" for k, v in stances.items())
            + ") — consider running a full Autonomous Decision Cycle for weighted voting."
        )

    return {
        "ask_id": ask_id,
        "question": clean_q,
        "language": lang,
        "direct_answer": direct_answer,
        "consensus_score": consensus_score,
        "generation": gen,
        "provider_mode": "local-engine",
        "data_analyzed": counts,
        "agent_thoughts": agent_thoughts,
        "sources": sources,
        "open_disagreements": open_disagreements,
        "discussion_id": discussion_id,
    }


# ---------------- SELF-HEALING DIAGNOSTICS & RECOVERY ----------------


def run_self_heal_check(actor: str = "NEXUS-HEALER", db_path=None) -> Dict[str, Any]:
    """Run automated health diagnostics and safely repair recoverable DB/state anomalies."""
    import json as _json
    from datetime import datetime, timezone

    checks_run = 0
    issues: List[str] = []
    fixes: List[str] = []
    now_iso = datetime.now(timezone.utc).isoformat()

    with get_connection(db_path) as connection:
        # 1. SQLite integrity check
        checks_run += 1
        integrity_row = connection.execute("PRAGMA integrity_check").fetchone()
        integrity_ok = bool(integrity_row and str(integrity_row[0]).lower() == "ok")
        if not integrity_ok:
            issues.append(f"SQLite integrity check warning: {integrity_row[0] if integrity_row else 'unknown'}")

        # 2. Missing default system settings
        checks_run += 1
        existing_keys = {
            r["key"] for r in connection.execute("SELECT key FROM system_state").fetchall()
        }
        for key, default_val in DEFAULT_SYSTEM_SETTINGS.items():
            if key not in existing_keys:
                issues.append(f"Missing system_state key '{key}'")
                connection.execute(
                    "INSERT OR IGNORE INTO system_state (key, value, updated_at) VALUES (?, ?, ?)",
                    (key, default_val, now_iso),
                )
                fixes.append(f"Restored default system setting '{key}'")

        # 3. Missing core council agents
        checks_run += 1
        existing_agents = {
            r["agent_id"] for r in connection.execute("SELECT agent_id FROM agents").fetchall()
        }
        for agent in DEFAULT_AGENTS:
            if agent["agent_id"] not in existing_agents:
                issues.append(f"Missing default agent '{agent['agent_id']}'")
                connection.execute(
                    """
                    INSERT OR IGNORE INTO agents (
                        agent_id, display_name, provider, model, role, persona,
                        status, generation, fitness_score, decision_weight,
                        traits_json, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, 'active', 1, 0.70, 1.00, ?, ?, ?)
                    """,
                    (
                        agent["agent_id"],
                        agent["display_name"],
                        agent["provider"],
                        agent["model"],
                        agent["role"],
                        agent["persona"],
                        _json.dumps(agent["traits"]),
                        now_iso,
                        now_iso,
                    ),
                )
                fixes.append(f"Restored default council agent '{agent['agent_id']}'")

        # 4. Clamp drifted agent fitness_score and decision_weight into safe bounds
        checks_run += 1
        bad_agents = connection.execute(
            """
            SELECT agent_id, fitness_score, decision_weight
            FROM agents
            WHERE fitness_score < 0.1 OR fitness_score > 1.0
               OR decision_weight < 0.3 OR decision_weight > 2.5
               OR fitness_score IS NULL OR decision_weight IS NULL
            """
        ).fetchall()
        for row in bad_agents:
            raw_fit = row["fitness_score"]
            raw_wt = row["decision_weight"]
            safe_fit = 0.70 if raw_fit is None else round(max(0.1, min(1.0, float(raw_fit))), 4)
            safe_wt = 1.00 if raw_wt is None else round(max(0.3, min(2.5, float(raw_wt))), 4)
            issues.append(f"Agent {row['agent_id']} stats out of range (fitness={raw_fit}, weight={raw_wt})")
            connection.execute(
                "UPDATE agents SET fitness_score = ?, decision_weight = ?, updated_at = ? WHERE agent_id = ?",
                (safe_fit, safe_wt, now_iso, row["agent_id"]),
            )
            fixes.append(f"Clamped {row['agent_id']} to fitness={safe_fit}, weight={safe_wt}")

        # 5. Recover stuck/incomplete decisions left in 'deliberating' state
        checks_run += 1
        stuck_rows = connection.execute(
            "SELECT id, topic FROM decisions WHERE status = 'deliberating'"
        ).fetchall()
        for row in stuck_rows:
            issues.append(f"Stuck decision #{row['id']} found in 'deliberating' state")
            connection.execute(
                """
                UPDATE decisions
                SET status = 'recovered',
                    outcome = CASE WHEN outcome = '' THEN 'Automatically recovered by NEXUS-01 Self-Healer.' ELSE outcome END,
                    completed_at = ?
                WHERE id = ?
                """,
                (now_iso, row["id"]),
            )
            fixes.append(f"Marked stuck decision #{row['id']} as 'recovered'")

        # 6. Clean orphaned decision_turns whose parent decision no longer exists
        checks_run += 1
        orphan_cursor = connection.execute(
            "DELETE FROM decision_turns WHERE decision_id NOT IN (SELECT id FROM decisions)"
        )
        if orphan_cursor.rowcount and orphan_cursor.rowcount > 0:
            issues.append(f"Found {orphan_cursor.rowcount} orphaned decision_turns")
            fixes.append(f"Removed {orphan_cursor.rowcount} orphaned decision_turns")

        # 7. Ensure numeric autonomy settings are valid integers
        checks_run += 1
        numeric_bounds = {
            "auto_interval_seconds": (15, 3600, 45),
            "evolve_every_cycles": (1, 20, 3),
            "max_debate_turns": (2, 8, 4),
            "generation": (1, 1_000_000, 1),
        }
        for key, (low, high, default_num) in numeric_bounds.items():
            row = connection.execute("SELECT value FROM system_state WHERE key = ?", (key,)).fetchone()
            raw_val = row["value"] if row else str(default_num)
            try:
                num = int(raw_val)
                clamped = max(low, min(high, num))
                if clamped != num:
                    raise ValueError("out of bounds")
            except (TypeError, ValueError):
                clamped = max(low, min(high, default_num))
                issues.append(f"Invalid system setting '{key}'={raw_val!r}")
                connection.execute(
                    "INSERT INTO system_state (key, value, updated_at) VALUES (?, ?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
                    (key, str(clamped), now_iso),
                )
                fixes.append(f"Repaired '{key}' to safe value {clamped}")

    if not issues:
        status = "healthy"
        summary = f"All {checks_run} self-healing checks passed with zero anomalies."
    elif len(fixes) >= len(issues):
        status = "healed"
        summary = f"Detected {len(issues)} issue(s) across {checks_run} checks and automatically repaired {len(fixes)}."
    else:
        status = "degraded"
        summary = f"Detected {len(issues)} issue(s) across {checks_run} checks; repaired {len(fixes)}."

    details = {
        "integrity_ok": integrity_ok,
        "issues": issues,
        "fixes": fixes,
    }
    event_id = record_healing_event(
        status=status,
        checks_run=checks_run,
        issues_found=len(issues),
        issues_fixed=len(fixes),
        summary=summary,
        details=details,
        db_path=db_path,
    )
    record_audit_event(
        event_type="self_heal_check",
        actor=actor,
        severity="warning" if issues else "info",
        details=summary,
        db_path=db_path,
    )
    return {
        "healing_id": event_id,
        "status": status,
        "checks_run": checks_run,
        "issues_found": len(issues),
        "issues_fixed": len(fixes),
        "summary": summary,
        "details": details,
    }


# ---------------- FULL AUTONOMOUS AI CYCLE ----------------


async def run_full_ai_cycle(
    initiated_by: str = "NEXUS-AUTOLOOP",
    force_evolve: bool = False,
    broadcast_fn: Optional[Callable[[Dict[str, Any]], Awaitable[None]]] = None,
    db_path=None,
) -> Dict[str, Any]:
    """Execute one complete autonomous cycle: goal -> decide -> self-heal -> evolve."""
    if is_system_killed(db_path=db_path):
        raise RuntimeError("System is in Emergency Lockdown (Kill Code active).")

    active_goals = get_goals(status="active", limit=1, db_path=db_path)
    created_goal = False
    if active_goals:
        goal = active_goals[0]
    else:
        topic, category, ctx, _ = propose_autonomous_topic(db_path=db_path)
        goal = create_goal(
            title=topic,
            description=ctx,
            category=category,
            priority=2,
            created_by=initiated_by,
            db_path=db_path,
        )
        created_goal = True

    decision = await run_decision_cycle(
        topic=goal["title"],
        context=goal["description"] or "",
        category=goal["category"] or "strategy",
        initiated_by=initiated_by,
        broadcast_fn=broadcast_fn,
        db_path=db_path,
    )

    # Advance goal progress based on consensus quality
    progress_gain = 35 if decision["consensus_score"] >= 0.72 else 25
    new_progress = min(100, int(goal.get("progress", 0)) + progress_gain)
    updated_goal = update_goal(
        goal_id=goal["id"],
        progress=new_progress,
        last_decision_id=decision["decision_id"],
        last_outcome=f"Decision #{decision['decision_id']} ({decision['status']}, {int(decision['consensus_score'] * 100)}% consensus)",
        db_path=db_path,
    )

    healing = run_self_heal_check(actor=initiated_by, db_path=db_path)

    evolution = None
    if force_evolve and not is_system_killed(db_path=db_path):
        evolution = await evolve_system(broadcast_fn=broadcast_fn, db_path=db_path)
    elif decision.get("evolution"):
        evolution = decision["evolution"]

    if broadcast_fn:
        await broadcast_fn({
            "type": "full_cycle",
            "goal_id": goal["id"],
            "decision_id": decision["decision_id"],
            "healing_status": healing["status"],
            "evolved": evolution is not None,
            "text": (
                f"Full AI Cycle complete: Goal #{goal['id']} ({updated_goal['progress'] if updated_goal else new_progress}%), "
                f"Decision #{decision['decision_id']}, Health={healing['status']}."
            ),
        })

    return {
        "goal": updated_goal or goal,
        "goal_auto_created": created_goal,
        "decision": decision,
        "healing": healing,
        "evolution": evolution,
    }
