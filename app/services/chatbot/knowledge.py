"""Knowledge base for the help chatbot: loads the JSON guide + books, searches them (BM25 keywords + optional
embeddings), and caches embedding vectors on disk.

Pure Python + numpy on purpose: no web framework, no network here (the embedding calls live in gemini.py), so it is
easy to test. Search works without any API key (keywords only); vectors, when available, make it understand meaning
and Arabic <-> English matching much better.
"""
import glob
import hashlib
import json
import math
import os
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field

import numpy as np

# ----------------------------------------------------------------------------- text normalisation
_AR_MARKS = re.compile("[\u0617-\u061A\u064B-\u0652\u0640]")  # diacritics + tatweel
_TOKEN = re.compile("[a-z0-9\u0621-\u064A]+")
_AR_PREFIXES = ("وال", "بال", "كال", "فال", "لل", "ال")
_STOP = set("""
a an the is are was were be been being of to in on at for from by with and or but not no do does did can could should would
i you he she it we they me my your our this that these those there here what which who whom how why when where
if then than so as into about over under up down out off just also very more most any some all each
في من على الى الي عن مع هو هي هم هذا هذه ده دي دا ان انا انت احنا ايه ازاي ليه امتي فين مين كام لو او و ما مش لا
بس كل اي يعني علشان عشان لان كان كانت بقي بقى ال
""".split())


def normalize(text):
    t = unicodedata.normalize("NFKC", text or "").lower()
    t = _AR_MARKS.sub("", t)
    t = re.sub("[إأآٱ]", "ا", t).replace("ى", "ي").replace("ة", "ه")
    return t


def tokenize(text):
    out = []
    for tok in _TOKEN.findall(normalize(text)):
        if len(tok) < 2 or tok in _STOP:
            continue
        if "\u0621" <= tok[0] <= "\u064A":  # Arabic word: strip common prefixes (the, with-the, ...)
            for p in _AR_PREFIXES:
                if tok.startswith(p) and len(tok) - len(p) >= 3:
                    tok = tok[len(p):]
                    break
        elif len(tok) > 3 and tok.endswith("s") and not tok.endswith("ss"):
            tok = tok[:-1]  # naive English plural
        out.append(tok)
    return out


# ----------------------------------------------------------------------------- chunks
@dataclass
class Chunk:
    id: str
    source: str          # "guide" (JSON) or "book"
    title: str
    text: str            # what the model gets to read
    search_text: str     # what is indexed (text + Arabic keywords + example questions)
    category: str = ""
    audience: list = field(default_factory=list)
    ref: str = ""        # file / page for books


def _site_chunk(e, filename):
    parts = [e["title"], e.get("summary", "")]
    if e.get("steps"):
        parts.append("Steps: " + " ".join(f"{i}) {s}" for i, s in enumerate(e["steps"], 1)))
    if e.get("audience"):
        parts.append("Who can do this: " + ", ".join(e["audience"]) + ".")
    text = "\n".join(p for p in parts if p)
    extra = " ".join(e.get("keywords_ar", []) + e.get("example_questions", []))
    # the title is repeated so that a question that matches a title ranks that entry first
    return Chunk(id=e["id"], source="guide", title=e["title"], text=text, search_text=f"{e['title']}\n{e['title']}\n{text}\n{extra}",
                 category=e.get("category", ""), audience=e.get("audience", []), ref=filename)


def load_site_chunks(site_dir):
    chunks = []
    for path in sorted(glob.glob(os.path.join(site_dir, "*.json"))):
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        for e in data.get("entries", []) if isinstance(data, dict) else []:
            chunks.append(_site_chunk(e, os.path.basename(path)))
    return chunks


def _hard_split(s, size):
    """A run of text with no sentence ends (bad PDF extraction, tables) is cut at spaces so no chunk gets huge."""
    out = []
    while len(s) > size:
        cut = s.rfind(" ", 0, size)
        cut = cut if cut > size // 2 else size
        out.append(s[:cut].strip())
        s = s[cut:].strip()
    return out + ([s] if s else [])


def split_text(text, size=1000, overlap=150):
    """Cut long text into pieces of about `size` characters at paragraph/sentence borders, with some overlap."""
    paras = [p.strip() for p in re.split(r"\n\s*\n", text or "") if p.strip()]
    pieces, cur = [], ""
    for p in paras:
        if len(p) > size:  # very long paragraph: split by sentence
            sentences = re.split(r"(?<=[.!?؟])\s+", p)
        else:
            sentences = [p]
        sentences = [piece for s in sentences for piece in _hard_split(s, size)]
        for s in sentences:
            if cur and len(cur) + len(s) + 1 > size:
                pieces.append(cur)
                cur = cur[-overlap:] + " " + s if overlap else s
            else:
                cur = f"{cur}\n{s}" if cur else s
    if cur.strip():
        pieces.append(cur)
    return [p.strip() for p in pieces if len(p.strip()) > 40]


def _read_pdf_pages(path):
    try:
        from pypdf import PdfReader
    except ImportError:
        print(f"[chatbot] pypdf is not installed, skipping {os.path.basename(path)}")
        return []
    try:
        return [(i, (pg.extract_text() or "")) for i, pg in enumerate(PdfReader(path).pages, 1)]
    except Exception as e:  # noqa: BLE001 - a broken PDF must not break the chatbot
        print(f"[chatbot] could not read {os.path.basename(path)}: {e}")
        return []


def load_book_chunks(books_dir):
    chunks = []
    if not os.path.isdir(books_dir):
        return chunks
    for path in sorted(glob.glob(os.path.join(books_dir, "*"))):
        name, ext = os.path.basename(path), os.path.splitext(path)[1].lower()
        stem = os.path.splitext(name)[0]
        if ext == ".pdf":
            pages = _read_pdf_pages(path)
        elif ext in (".txt", ".md"):
            with open(path, encoding="utf-8", errors="ignore") as fh:
                pages = [(None, fh.read())]
        else:
            continue
        for page_no, text in pages:
            for n, piece in enumerate(split_text(text), 1):
                ref = f"{name}, p.{page_no}" if page_no else name
                cid = f"book:{stem}:{page_no or 0}:{n}"
                chunks.append(Chunk(id=cid, source="book", title=stem if not page_no else f"{stem} (p.{page_no})",
                                    text=piece, search_text=piece, category="book", ref=ref))
    return chunks


# ----------------------------------------------------------------------------- BM25
class BM25:
    def __init__(self, docs, k1=1.5, b=0.75):
        self.k1, self.b = k1, b
        self.tf = [Counter(d) for d in docs]
        self.len = [len(d) for d in docs]
        self.avg = (sum(self.len) / len(docs)) if docs else 0.0
        df = Counter()
        for c in self.tf:
            df.update(c.keys())
        n = len(docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def scores(self, query_tokens):
        out = np.zeros(len(self.tf), dtype=np.float32)
        for t in set(query_tokens):
            idf = self.idf.get(t)
            if idf is None:
                continue
            for i, c in enumerate(self.tf):
                f = c.get(t)
                if f:
                    out[i] += idf * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * self.len[i] / (self.avg or 1)))
        return out


# ----------------------------------------------------------------------------- embedding cache
def text_key(model, text):
    return hashlib.sha1(f"{model}\n{text}".encode("utf-8")).hexdigest()


class EmbeddingCache:
    """vectors on disk (float16, .npz): {sha1(model+text) -> vector}. A changed text simply gets a new key."""

    def __init__(self, path):
        self.path, self.vecs = path, {}
        if path and os.path.exists(path):
            try:
                z = np.load(path, allow_pickle=False)
                for h, v in zip(z["keys"].tolist(), z["vecs"]):
                    self.vecs[h] = v.astype(np.float32)
            except Exception as e:  # noqa: BLE001
                print(f"[chatbot] embedding cache unreadable, starting empty: {e}")

    def get(self, key):
        return self.vecs.get(key)

    def put(self, key, vec):
        self.vecs[key] = np.asarray(vec, dtype=np.float32)

    def save(self, keep_keys=None):
        if not self.path:
            return
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        keys = [k for k in self.vecs if keep_keys is None or k in keep_keys]
        if not keys:
            return
        tmp = self.path + ".tmp"
        with open(tmp, "wb") as fh:  # write, then swap: another process never reads a half-written file
            np.savez_compressed(fh, keys=np.array(keys), vecs=np.stack([self.vecs[k] for k in keys]).astype(np.float16))
        os.replace(tmp, self.path)


def _unit(v):
    v = np.asarray(v, dtype=np.float32)
    n = float(np.linalg.norm(v))
    return v / n if n else v


# page -> categories that should rank a bit higher while the user is on that page
PAGE_CATEGORIES = {"/map": {"map", "pages"}, "/changes": {"changes"}, "/review": {"review"}, "/notifications": {"notifications"},
                   "/admin": {"admin"}, "/": {"pages", "overview"}}


class KnowledgeBase:
    def __init__(self, site_dir, books_dir, cache_path=None, embed_model=""):
        self.site_dir, self.books_dir, self.cache_path, self.embed_model = site_dir, books_dir, cache_path, embed_model
        self.chunks = load_site_chunks(site_dir) + load_book_chunks(books_dir)
        self.bm25 = BM25([tokenize(c.search_text) for c in self.chunks])
        self.cache = EmbeddingCache(cache_path)
        self._matrix = None
        self._matrix_idx = []
        self.refresh_vectors()

    # -- vectors
    def key_of(self, chunk):
        return text_key(self.embed_model, chunk.search_text)

    def missing_vectors(self):
        return [c for c in self.chunks if self.cache.get(self.key_of(c)) is None]

    def refresh_vectors(self):
        idx, rows = [], []
        for i, c in enumerate(self.chunks):
            v = self.cache.get(self.key_of(c))
            if v is not None:
                idx.append(i)
                rows.append(_unit(v))
        self._matrix = np.stack(rows) if rows else None
        self._matrix_idx = idx

    @property
    def has_vectors(self):
        return self._matrix is not None

    def add_vectors(self, chunks, vectors):
        for c, v in zip(chunks, vectors):
            self.cache.put(self.key_of(c), v)
        self.refresh_vectors()

    def save_cache(self):
        self.cache.save(keep_keys={self.key_of(c) for c in self.chunks})

    # -- search
    def search(self, query, k=6, query_vec=None, page=None):
        """Returns [(chunk, fused_score, keyword_score)] best first. Keyword and vector rankings are merged with
        reciprocal-rank fusion, so neither scale dominates."""
        bm = self.bm25.scores(tokenize(query)) if self.chunks else np.zeros(0)
        fused = Counter()
        for rank, i in enumerate([i for i in np.argsort(-bm)[:30] if bm[i] > 0]):
            fused[int(i)] += 1.0 / (60 + rank)
        if query_vec is not None and self._matrix is not None:
            sims = self._matrix @ _unit(query_vec)
            for rank, j in enumerate(np.argsort(-sims)[:30]):
                if sims[j] > 0.3:
                    fused[self._matrix_idx[int(j)]] += 1.0 / (60 + rank)
        boost = PAGE_CATEGORIES.get(page or "", set())
        for i in list(fused):
            if self.chunks[i].category in boost:
                fused[i] *= 1.15
        ranked = sorted(fused.items(), key=lambda kv: -kv[1])[:k]
        return [(self.chunks[i], float(s), float(bm[i])) for i, s in ranked]

    def signature(self):
        """Changes when any guide/book file changes, so the app can reload the index without a restart."""
        sig = []
        paths = [p for d in (self.site_dir, self.books_dir) for p in sorted(glob.glob(os.path.join(d, "*")))]
        if getattr(self, "cache_path", None):
            paths.append(self.cache_path)  # new vectors computed in the background are picked up automatically
        for p in paths:
            try:
                sig.append((p, os.path.getmtime(p)))
            except OSError:
                pass
        return tuple(sig)
