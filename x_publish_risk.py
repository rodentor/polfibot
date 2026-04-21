"""
x_publish_risk.py — Deterministic behavioral safeguards before X post/reply (403 risk reduction).

Editorial logic untouched. State in X_PUBLISH_STATE_FILE (atomic JSON).
"""

from __future__ import annotations

import hashlib
import random
import re
import time
import uuid
from dataclasses import dataclass
from typing import Any

import config as cfg
from logger_config import bot_logger

_DEFAULT_STATE: dict[str, Any] = {
    "schema_version": 1,
    "last_action_at": None,
    "last_post_at": None,
    "last_reply_at": None,
    "recent_successful_publishes": [],
    "reply_queue": [],
    "recent_403_events": [],
    "self_author_id": None,
}


def _state_path() -> str:
    return getattr(cfg, "X_PUBLISH_STATE_FILE", "x_publish_state.json")


def load_state() -> dict[str, Any]:
    raw = cfg.safe_json_load(_state_path(), default=lambda: {})
    if not isinstance(raw, dict):
        raw = {}
    out = {**_DEFAULT_STATE, **raw}
    out.setdefault("recent_successful_publishes", [])
    out.setdefault("reply_queue", [])
    out.setdefault("recent_403_events", [])
    return out


def save_state(state: dict[str, Any]) -> None:
    cfg.atomic_json_write(_state_path(), state)


def normalize_text_for_risk(text: str) -> str:
    if not text:
        return ""
    t = text.lower()
    t = re.sub(r"https?://\S+", " ", t)
    t = re.sub(r"[^\w\s]", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t


def normalized_text_hash(text: str) -> str:
    n = normalize_text_for_risk(text)
    return hashlib.sha256(n.encode("utf-8")).hexdigest()[:32]


def _tokens(s: str) -> set[str]:
    return {w for w in s.split() if len(w) >= 2}


def _shingles(s: str, n: int = 3) -> set[str]:
    words = s.split()
    if len(words) < n:
        return set()
    return {" ".join(words[i : i + n]) for i in range(len(words) - n + 1)}


def jaccard(a: set[str], b: set[str]) -> float:
    if not a and not b:
        return 0.0
    if not a or not b:
        return 0.0
    inter = len(a & b)
    union = len(a | b)
    return inter / union if union else 0.0


def max_overlap_vs_history(body_text: str, history: list[dict]) -> tuple[float, bool]:
    """Returns (max_jaccard, exact_hash_match). Hash matches record_successful_publish."""
    norm = _trim_norm_text(body_text)
    h_new = normalized_text_hash(body_text)
    tok_new = _tokens(norm)
    sh_new = _shingles(norm, 3)
    max_score = 0.0
    exact = False
    for rec in history:
        prev = rec.get("normalized_text") or ""
        if not prev:
            continue
        if rec.get("normalized_text_hash") == h_new:
            exact = True
            max_score = 1.0
            break
        tok_p = _tokens(prev)
        sh_p = _shingles(prev, 3)
        s1 = jaccard(tok_new, tok_p)
        s2 = jaccard(sh_new, sh_p)
        max_score = max(max_score, s1, s2)
    return max_score, exact


def derive_cluster_id(event: dict | None) -> str:
    ev = event or {}
    mid = ev.get("market_id") or ev.get("id")
    if mid is not None and str(mid).strip():
        return f"market:{mid}"
    sid = ev.get("story_id") or ev.get("canonical_story_id")
    if sid is not None and str(sid).strip():
        return f"story:{sid}"
    cat = (ev.get("category") or ev.get("cat_slug") or "").strip().lower()
    if cat:
        return f"cat:{cat}"
    nk = ev.get("normalized_topic_key") or ""
    if nk:
        h = hashlib.sha256(str(nk).lower().encode()).hexdigest()[:16]
        return f"topic:{h}"
    return "unknown_cluster"


def main_post_body_for_preflight(news_cast: str) -> str:
    """Same body as main tweet (no URL) — must match post_x normalization."""
    from x_bot import _build_body_only
    from publish_text_contract import normalize_unicode_dashes

    return normalize_unicode_dashes(_build_body_only(news_cast))


def ensure_self_author_id(creds: dict | None) -> str | None:
    """Parent tweet author id when replying to own post — persisted in shared state."""
    if not creds:
        return None
    st = load_state()
    sid = st.get("self_author_id")
    if sid:
        return str(sid)
    from x_engagement import _get_bot_user_id

    uid = _get_bot_user_id(creds)
    if not uid:
        return None
    st = load_state()
    st["self_author_id"] = str(uid)
    save_state(st)
    return str(uid)


def is_parent_tweet_pending_reply(parent_tweet_id: str) -> bool:
    state = load_state()
    for q in state.get("reply_queue") or []:
        if (
            str(q.get("parent_tweet_id")) == str(parent_tweet_id)
            and q.get("queue_status") == "pending"
        ):
            return True
    return False


def _trim_norm_text(s: str) -> str:
    m = int(getattr(cfg, "X_PUBLISH_NORMALIZED_TEXT_MAX_LEN", 280))
    n = normalize_text_for_risk(s)
    return n[:m]


def _cap_history(lst: list, max_n: int) -> list:
    if len(lst) <= max_n:
        return lst
    return lst[-max_n:]


def _now() -> float:
    return time.time()


def _count_same_author_replies_24h(state: dict, author_id: str | None) -> int:
    if not author_id:
        return 0
    cutoff = _now() - 86400.0
    n = 0
    for rec in state.get("recent_successful_publishes") or []:
        if rec.get("action_type") != "reply":
            continue
        if str(rec.get("target_author_id") or "") != str(author_id):
            continue
        if float(rec.get("published_at") or 0) >= cutoff:
            n += 1
    return n


def _count_same_thread_replies_24h(state: dict, parent_id: str | None) -> int:
    if not parent_id:
        return 0
    cutoff = _now() - 86400.0
    n = 0
    for rec in state.get("recent_successful_publishes") or []:
        if rec.get("action_type") != "reply":
            continue
        if str(rec.get("target_tweet_id") or "") != str(parent_id):
            continue
        if float(rec.get("published_at") or 0) >= cutoff:
            n += 1
    return n


def _count_cluster_posts_10m(state: dict, cluster_id: str) -> int:
    cutoff = _now() - 600.0
    n = 0
    for rec in state.get("recent_successful_publishes") or []:
        if str(rec.get("cluster_id") or "") != str(cluster_id):
            continue
        if float(rec.get("published_at") or 0) >= cutoff:
            n += 1
    return n


def recent_403_blocks_parent(state: dict, parent_tweet_id: str | None) -> bool:
    if not parent_tweet_id:
        return False
    cool = float(getattr(cfg, "X_PUBLISH_RECENT_403_SAME_PARENT_COOLDOWN_SECONDS", 3600))
    cutoff = _now() - cool
    for ev in state.get("recent_403_events") or []:
        if str(ev.get("target_tweet_id") or "") != str(parent_tweet_id):
            continue
        if float(ev.get("failed_at") or 0) >= cutoff:
            return True
    return False


@dataclass
class PreflightResult:
    action_type: str
    seconds_since_last_action: float | None
    seconds_since_last_post: float | None
    seconds_since_last_reply: float | None
    same_author_replies_last_24h: int
    same_thread_replies_last_24h: int
    cluster_posts_last_10m: int
    normalized_hash_match: bool
    text_overlap_score: float
    recent_403_same_parent_window: bool
    risk_level: str
    decision: str  # allow | skip
    skip_reason: str = ""


def run_preflight(
    *,
    action_type: str,
    body_text: str,
    cluster_id: str,
    target_author_id: str | None,
    target_tweet_id: str | None,
    state: dict[str, Any],
) -> PreflightResult:
    now = _now()
    la = state.get("last_action_at")
    lp = state.get("last_post_at")
    lr = state.get("last_reply_at")

    def _delta(ts):
        if ts is None:
            return None
        try:
            return max(0.0, now - float(ts))
        except (TypeError, ValueError):
            return None

    sa = _delta(la)
    sp = _delta(lp)
    sr = _delta(lr)

    hist = list(state.get("recent_successful_publishes") or [])
    overlap, hmatch = max_overlap_vs_history(body_text, hist)

    sauth = target_author_id if action_type == "reply" else None
    sthr = target_tweet_id if action_type == "reply" else None
    same_a = _count_same_author_replies_24h(state, sauth)
    same_th = _count_same_thread_replies_24h(state, sthr) if action_type == "reply" else 0

    c10 = _count_cluster_posts_10m(state, cluster_id)
    if cluster_id == "unknown_cluster":
        max_c = int(getattr(cfg, "X_PUBLISH_UNKNOWN_CLUSTER_MAX_POSTS_10M", 5))
    else:
        max_c = int(getattr(cfg, "X_PUBLISH_MAX_CLUSTER_POSTS_10M", 3))

    parent_403 = False
    if action_type == "reply" and target_tweet_id:
        parent_403 = recent_403_blocks_parent(state, target_tweet_id)

    # skip rules
    reasons: list[str] = []
    min_post = float(getattr(cfg, "X_PUBLISH_MIN_SECONDS_BETWEEN_POSTS", 30))
    min_rep = float(getattr(cfg, "X_PUBLISH_MIN_SECONDS_BETWEEN_REPLIES", 45))
    max_a = int(getattr(cfg, "X_PUBLISH_MAX_SAME_AUTHOR_REPLIES_24H", 2))
    max_th = int(getattr(cfg, "X_PUBLISH_MAX_SAME_THREAD_REPLIES_24H", 1))
    max_ov = float(getattr(cfg, "X_PUBLISH_MAX_TEXT_OVERLAP_SCORE", 0.82))

    if action_type == "post" and sp is not None and sp < min_post:
        reasons.append("min_seconds_between_posts")
    if action_type == "reply" and sr is not None and sr < min_rep:
        reasons.append("min_seconds_between_replies")
    if action_type == "reply" and same_a > max_a:
        reasons.append("same_author_cap")
    if action_type == "reply" and same_th >= max_th:
        reasons.append("same_thread_cap")
    if c10 >= max_c:
        reasons.append("cluster_cap")
    if hmatch:
        reasons.append("hash_match")
    if overlap > max_ov:
        reasons.append("text_overlap")
    if parent_403:
        reasons.append("recent_403_same_parent")

    risk = "low"
    if reasons:
        risk = "high" if len(reasons) >= 2 else "medium"
    decision = "skip" if reasons else "allow"
    pr = PreflightResult(
        action_type=action_type,
        seconds_since_last_action=sa,
        seconds_since_last_post=sp,
        seconds_since_last_reply=sr,
        same_author_replies_last_24h=same_a,
        same_thread_replies_last_24h=same_th,
        cluster_posts_last_10m=c10,
        normalized_hash_match=hmatch,
        text_overlap_score=round(overlap, 4),
        recent_403_same_parent_window=parent_403,
        risk_level=risk,
        decision=decision,
        skip_reason=",".join(reasons),
    )

    bot_logger.info(
        "[XPreflight] action_type=%s delta_action=%s delta_post=%s delta_reply=%s "
        "same_author_24h=%d same_thread_24h=%d cluster_10m=%d "
        "normalized_hash_match=%s text_overlap_score=%s recent_403_same_parent_window=%s "
        "risk=%s decision=%s skip_reason=%s",
        action_type,
        f"{sa:.1f}" if sa is not None else "na",
        f"{sp:.1f}" if sp is not None else "na",
        f"{sr:.1f}" if sr is not None else "na",
        same_a,
        same_th,
        c10,
        hmatch,
        pr.text_overlap_score,
        parent_403,
        risk,
        decision,
        pr.skip_reason or "-",
    )
    return pr


def record_successful_publish(
    *,
    action_type: str,
    body_text: str,
    cluster_id: str,
    target_author_id: str | None,
    target_tweet_id: str | None,
    queue_origin: str | None,
) -> None:
    state = load_state()
    now = _now()
    norm = _trim_norm_text(body_text)
    rec = {
        "action_type": action_type,
        "published_at": now,
        "target_author_id": target_author_id,
        "target_tweet_id": target_tweet_id,
        "cluster_id": cluster_id,
        "normalized_text_hash": normalized_text_hash(body_text),
        "normalized_text": norm,
        "queue_origin_if_any": queue_origin,
    }
    hist = list(state.get("recent_successful_publishes") or [])
    hist.append(rec)
    max_r = int(getattr(cfg, "X_PUBLISH_RECENT_HISTORY_MAX_RECORDS", 200))
    state["recent_successful_publishes"] = _cap_history(hist, max_r)
    state["last_action_at"] = now
    if action_type == "post":
        state["last_post_at"] = now
    else:
        state["last_reply_at"] = now
    save_state(state)


def record_403_event(
    *,
    action_type: str,
    target_author_id: str | None,
    target_tweet_id: str | None,
    cluster_id: str,
    preflight: PreflightResult | None,
    likely_cause: str,
) -> None:
    state = load_state()
    ev = {
        "action_type": action_type,
        "target_author_id": target_author_id,
        "target_tweet_id": target_tweet_id,
        "cluster_id": cluster_id,
        "failed_at": _now(),
        "likely_cause": likely_cause,
    }
    r403 = list(state.get("recent_403_events") or [])
    r403.append(ev)
    max_e = int(getattr(cfg, "X_PUBLISH_RECENT_403_MAX_RECORDS", 100))
    state["recent_403_events"] = _cap_history(r403, max_e)
    save_state(state)

    bot_logger.warning(
        "[X403Audit] action_type=%s target_author_id=%s target_tweet_id=%s "
        "delta_action=%s delta_post=%s delta_reply=%s same_author_24h=%d same_thread_24h=%d "
        "cluster_10m=%d normalized_hash_match=%s text_overlap_score=%s likely_cause=%s",
        action_type,
        target_author_id,
        target_tweet_id,
        f"{preflight.seconds_since_last_action:.1f}" if preflight and preflight.seconds_since_last_action is not None else "na",
        f"{preflight.seconds_since_last_post:.1f}" if preflight and preflight.seconds_since_last_post is not None else "na",
        f"{preflight.seconds_since_last_reply:.1f}" if preflight and preflight.seconds_since_last_reply is not None else "na",
        preflight.same_author_replies_last_24h if preflight else -1,
        preflight.same_thread_replies_last_24h if preflight else -1,
        preflight.cluster_posts_last_10m if preflight else -1,
        preflight.normalized_hash_match if preflight else False,
        preflight.text_overlap_score if preflight else -1.0,
        likely_cause,
    )


def classify_403_cause(preflight: PreflightResult | None) -> str:
    if preflight is None:
        return "unknown"
    if preflight.recent_403_same_parent_window:
        return "same_thread_risk"
    if preflight.text_overlap_score > float(getattr(cfg, "X_PUBLISH_MAX_TEXT_OVERLAP_SCORE", 0.82)):
        return "text_repetition_risk"
    if preflight.cluster_posts_last_10m >= int(getattr(cfg, "X_PUBLISH_MAX_CLUSTER_POSTS_10M", 3)):
        return "cluster_risk"
    if preflight.same_author_replies_last_24h > int(getattr(cfg, "X_PUBLISH_MAX_SAME_AUTHOR_REPLIES_24H", 2)):
        return "same_target_risk"
    if preflight.seconds_since_last_action is not None and preflight.seconds_since_last_action < 60:
        return "pacing_risk"
    return "unknown"


def enqueue_reply(
    *,
    reply_text: str,
    parent_tweet_id: str,
    target_author_id: str,
    topic_cluster_id: str,
    source: str = "engagement",
) -> str | None:
    if not getattr(cfg, "X_PUBLISH_RISK_ENABLED", True):
        return None
    state0 = load_state()
    for q in state0.get("reply_queue") or []:
        if (
            str(q.get("parent_tweet_id")) == str(parent_tweet_id)
            and q.get("queue_status") == "pending"
        ):
            ex = str(q.get("queue_id") or "")
            bot_logger.info(
                "[XReplyQueue] event=enqueued_duplicate parent_tweet_id=%s queue_id=%s",
                parent_tweet_id,
                ex,
            )
            return ex or None
    tmin = float(getattr(cfg, "X_PUBLISH_REPLY_DELAY_MIN_SECONDS", 25))
    tmax = float(getattr(cfg, "X_PUBLISH_REPLY_DELAY_MAX_SECONDS", 70))
    jitter = random.uniform(tmin, tmax)
    now = _now()
    earliest = now + jitter
    qid = str(uuid.uuid4())
    item = {
        "queue_id": qid,
        "reply_text": reply_text,
        "parent_tweet_id": str(parent_tweet_id),
        "target_author_id": str(target_author_id),
        "created_at": now,
        "earliest_send_time": earliest,
        "topic_cluster_id": topic_cluster_id,
        "normalized_text_hash": normalized_text_hash(reply_text),
        "queue_status": "pending",
        "source": source,
    }
    state = load_state()
    state.setdefault("reply_queue", []).append(item)
    save_state(state)
    bot_logger.info(
        "[XReplyQueue] event=enqueued parent_tweet_id=%s target_author_id=%s "
        "earliest_send_time=%.1f cluster_id=%s queue_status=pending queue_id=%s",
        parent_tweet_id,
        target_author_id,
        earliest,
        topic_cluster_id,
        qid,
    )
    return qid


def _transition_queue(item: dict, new_status: str, event: str) -> None:
    bot_logger.info(
        "[XReplyQueue] event=%s queue_id=%s parent_tweet_id=%s target_author_id=%s "
        "earliest_send_time=%.1f cluster_id=%s queue_status=%s",
        event,
        item.get("queue_id"),
        item.get("parent_tweet_id"),
        item.get("target_author_id"),
        float(item.get("earliest_send_time") or 0),
        item.get("topic_cluster_id"),
        new_status,
    )


def process_reply_queue(creds: dict | None) -> dict[str, int]:
    """Drain ready replies. Successful sends are removed from the queue."""
    from x_engagement import _post_reply_to_tweet_meta

    out = {"processed": 0, "sent": 0, "blocked": 0, "failed": 0, "expired": 0}
    if not getattr(cfg, "X_PUBLISH_RISK_ENABLED", True) or not creds:
        return out

    now = _now()
    ttl = float(getattr(cfg, "X_PUBLISH_REPLY_QUEUE_TTL_SECONDS", 86400))
    state = load_state()
    queue = list(state.get("reply_queue") or [])
    new_q: list[dict] = []

    for item in queue:
        st = item.get("queue_status")
        if st != "pending":
            new_q.append(item)
            continue

        created = float(item.get("created_at") or 0)
        if now - created > ttl:
            item = {**item, "queue_status": "expired"}
            _transition_queue(item, "expired", "expired")
            new_q.append(item)
            out["expired"] += 1
            continue

        earliest = float(item.get("earliest_send_time") or 0)
        if now < earliest:
            new_q.append(item)
            continue

        bot_logger.info(
            "[XReplyQueue] event=ready queue_id=%s parent_tweet_id=%s target_author_id=%s "
            "earliest_send_time=%.1f cluster_id=%s queue_status=pending",
            item.get("queue_id"),
            item.get("parent_tweet_id"),
            item.get("target_author_id"),
            earliest,
            item.get("topic_cluster_id"),
        )

        parent = str(item.get("parent_tweet_id") or "")
        text = str(item.get("reply_text") or "")
        author = str(item.get("target_author_id") or "")
        cluster = str(item.get("topic_cluster_id") or "unknown_cluster")

        state = load_state()
        pf = run_preflight(
            action_type="reply",
            body_text=text,
            cluster_id=cluster,
            target_author_id=author,
            target_tweet_id=parent,
            state=state,
        )
        if pf.decision != "allow":
            item = {**item, "queue_status": "blocked_preflight"}
            _transition_queue(item, "blocked_preflight", "blocked")
            new_q.append(item)
            out["blocked"] += 1
            continue

        rid, http_st = _post_reply_to_tweet_meta(parent, text, creds)
        out["processed"] += 1
        if rid:
            record_successful_publish(
                action_type="reply",
                body_text=text,
                cluster_id=cluster,
                target_author_id=author,
                target_tweet_id=parent,
                queue_origin=item.get("source"),
            )
            try:
                from x_engagement import _load_state, _save_state, _record_reply, _record_action

                eng_state = _load_state()
                _record_reply(
                    eng_state,
                    parent,
                    reply_id=str(rid),
                    market_title="",
                    username="",
                )
                _record_action(eng_state, "reply", "queue_drain")
                _save_state(eng_state)
            except Exception as _eng_e:
                bot_logger.warning(
                    "[XReplyQueue] engagement state update failed: %s", _eng_e
                )
            sent_item = {**item, "queue_status": "sent"}
            _transition_queue(sent_item, "sent", "sent")
            out["sent"] += 1
            continue

        if http_st == 403:
            record_403_event(
                action_type="reply",
                target_author_id=author,
                target_tweet_id=parent,
                cluster_id=cluster,
                preflight=pf,
                likely_cause=classify_403_cause(pf),
            )
        item = {**item, "queue_status": "failed_publish"}
        _transition_queue(item, "failed_publish", "failed")
        new_q.append(item)
        out["failed"] += 1

    state = load_state()
    state["reply_queue"] = new_q
    save_state(state)
    return out
