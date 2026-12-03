"""Chatbot core tests: no network, no Flask app needed (Gemini is replaced by a fake)."""
import os

import pytest

from app.services.chatbot import gemini, service
from app.services.chatbot.knowledge import KnowledgeBase, split_text, tokenize

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SITE, BOOKS = os.path.join(HERE, "knowledge", "site"), os.path.join(HERE, "knowledge", "books")


def cfg(tmp_path, key=""):
    return {"GEMINI_API_KEY": key, "GEMINI_MODEL": "m1", "GEMINI_FALLBACK_MODELS": "m2", "GEMINI_EMBED_MODEL": "e1",
            "GEMINI_THINKING_LEVEL": "", "CHATBOT_TOP_K": 6, "CHATBOT_SITE_DIR": SITE, "CHATBOT_BOOKS_DIR": str(tmp_path),
            "CHATBOT_CACHE": str(tmp_path / "cache" / "emb.npz")}


def test_arabic_and_english_tokens():
    assert "ارسم" in tokenize("ازاي ارسم المنطقة؟")
    assert "region" in tokenize("Regions")  # plural stripped
    assert tokenize("ال") == []


@pytest.mark.parametrize("q,want", [
    ("How do I draw a region?", "howto-draw-region"), ("ازاي احمل تقرير؟", "howto-report"),
    ("مين هيستفيد من الموقع؟", "who-benefits"), ("ليه مش قادر ارسم منطقة؟", "faq-cant-draw"),
    ("What is the review threshold?", "howto-admin-thresholds"), ("الصور جاية منين؟", "data-source")])
def test_keyword_search_finds_the_right_entry(q, want):
    kb = KnowledgeBase(SITE, BOOKS)
    assert want in [c.id for c, _, _ in kb.search(q, k=6)]


def test_off_topic_has_no_keyword_match():
    kb = KnowledgeBase(SITE, BOOKS)
    assert all(bm == 0 for _, _, bm in kb.search("best pizza recipe in town", k=3))


def test_books_are_chunked_and_searchable(tmp_path):
    (tmp_path / "handbook.txt").write_text(
        "Sentinel-2 carries a multispectral instrument with thirteen spectral bands.\n\n" + "The red edge bands help to study vegetation. " * 30,
        encoding="utf-8")
    kb = KnowledgeBase(SITE, str(tmp_path))
    hits = kb.search("which instrument does Sentinel-2 carry spectral bands", k=3)
    assert any(c.source == "book" for c, _, _ in hits)
    assert all(len(p) < 1400 for p in split_text("word " * 2000))


def test_vectors_are_used_and_cached(tmp_path):
    kb = KnowledgeBase(SITE, str(tmp_path), cache_path=str(tmp_path / "c.npz"), embed_model="e1")
    todo = kb.missing_vectors()
    assert len(todo) == len(kb.chunks)
    import numpy as np
    rng = np.random.default_rng(0)
    vecs = rng.normal(size=(len(todo), 16))
    kb.add_vectors(todo, vecs)
    kb.save_cache()
    kb2 = KnowledgeBase(SITE, str(tmp_path), cache_path=str(tmp_path / "c.npz"), embed_model="e1")
    assert kb2.has_vectors and not kb2.missing_vectors()
    target = kb2.chunks[5]
    best = kb2.search("zzzz", k=1, query_vec=vecs[5])  # no keyword match: vector alone must find it
    assert best and best[0][0].id == target.id
    assert KnowledgeBase(SITE, str(tmp_path), cache_path=str(tmp_path / "c.npz"), embed_model="other").missing_vectors()


def _fake_generate(monkeypatch, reply="Press **Draw a region on the map**.", fail=None):
    calls = []

    def fake(key, model, system, contents, **kw):
        calls.append({"model": model, "system": system, "contents": contents})
        if fail and fail.get(model):
            raise gemini.GeminiError(fail[model], "x")
        return reply
    monkeypatch.setattr(gemini, "generate", fake)
    return calls


def test_offline_mode_without_key(tmp_path):
    r = service.answer("How do I draw a region?", [], "/map", "user", cfg(tmp_path), suggestions=["a"])
    assert r["mode"] == "offline" and "Draw a region" in r["answer"] and r["sources"]


def test_gemini_gets_context_role_and_rules(tmp_path, monkeypatch):
    calls = _fake_generate(monkeypatch)
    monkeypatch.setattr(gemini, "embed", lambda *a, **k: (_ for _ in ()).throw(gemini.GeminiError("network", "x")))
    r = service.answer("How do I draw a region?", [], "/map", "user", cfg(tmp_path, key="K"))
    assert r["mode"] == "gemini" and r["answer"].startswith("Press")
    last = calls[0]["contents"][-1]["parts"][0]["text"]
    assert "USER ROLE: user" in last and "CONTEXT:" in last and "howto" not in last and "Draw a region" in last
    assert "Answer ONLY from the CONTEXT" in calls[0]["system"]


def test_history_alternates_and_starts_with_user():
    h = [{"role": "assistant", "text": "hi"}, {"role": "user", "text": "a"}, {"role": "user", "text": "b"},
         {"role": "assistant", "text": "c"}, {"role": "user", "text": "pending"}]
    out = service._history_to_contents(h)
    assert [t["role"] for t in out] == ["user", "model"] and "a\nb" in out[0]["parts"][0]["text"]


def test_falls_back_to_second_model_when_first_not_found(tmp_path, monkeypatch):
    calls = _fake_generate(monkeypatch, fail={"m1": "not_found"})
    monkeypatch.setattr(gemini, "embed", lambda *a, **k: [[1.0, 0.0]])
    r = service.answer("How do I get a report?", [], "/", "admin", cfg(tmp_path, key="K"))
    assert r["mode"] == "gemini" and [c["model"] for c in calls] == ["m1", "m2"]


def test_gemini_failure_degrades_to_offline_with_notice(tmp_path, monkeypatch):
    _fake_generate(monkeypatch, fail={"m1": "quota"})
    r = service.answer("How do I get a report?", [], "/", "admin", cfg(tmp_path, key="K"))
    assert r["mode"] == "offline" and "busy" in r["notice"] and r["answer"]


def test_short_followup_uses_previous_question_for_search(tmp_path):
    hist = [{"role": "user", "text": "How do I draw a region?"}, {"role": "assistant", "text": "..."}]
    r = service.answer("and who can?", hist, "/map", "user", cfg(tmp_path))
    assert any("region" in s["title"].lower() for s in r["sources"])


def test_rate_limiter():
    rl = service.RateLimiter()
    assert all(rl.allow("u", 3) for _ in range(3)) and not rl.allow("u", 3) and rl.allow("v", 3)


def test_gemini_client_parses_answer_and_skips_thoughts(monkeypatch):
    class R:
        status_code = 200
        def json(self):
            return {"candidates": [{"content": {"parts": [{"text": "hidden", "thought": True}, {"text": "Hello"}]}}]}
    seen = {}
    def fake_post(url, json=None, timeout=None, headers=None):
        seen.update(url=url, headers=headers, body=json)
        return R()
    monkeypatch.setattr(gemini.requests, "post", fake_post)
    assert gemini.generate("KEY", "mod", "sys", [{"role": "user", "parts": [{"text": "q"}]}]) == "Hello"
    assert seen["url"].endswith("models/mod:generateContent") and seen["headers"]["x-goog-api-key"] == "KEY"
    assert seen["body"]["system_instruction"]["parts"][0]["text"] == "sys"


def test_embedding_is_paced_resumable_and_survives_quota_errors(tmp_path, monkeypatch):
    c = cfg(tmp_path, key="K")
    c.update(CHATBOT_EMBED_BATCH=10, CHATBOT_EMBED_PACE=0, CHATBOT_EMBED_RETRY_WAIT=0)
    service._kb = None
    calls = {"n": 0}

    def flaky(key, model, texts, batch=50, timeout=60):
        calls["n"] += 1
        if calls["n"] in (3, 4, 5, 6):  # quota errors on the 3rd batch, more than the retries allow
            raise gemini.GeminiError("quota", "slow down")
        return [[float(len(t) % 7), 1.0, 0.5] for t in texts]
    monkeypatch.setattr(gemini, "embed", flaky)
    first = service.build_index(c, log=lambda *_: None)
    assert 0 < first["embedded_now"] < first["chunks"] and first["remaining"] > 0 and first["has_vectors"]
    service._kb = None
    second = service.build_index(c, log=lambda *_: None)  # continues from the saved vectors
    assert second["remaining"] == 0 and second["embedded_now"] == first["remaining"]
