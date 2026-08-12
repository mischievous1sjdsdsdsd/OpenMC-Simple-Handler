"""Lightweight RAG retriever — pure stdlib TF-IDF (char n-gram) + cosine.

Philosophy mirrors the reference project: character n-grams handle Chinese
text without a word segmenter, and TF-IDF weighting is simple and dependency-
free so it runs anywhere. Swap in an embedding model later by replacing
_search() if desired.

Usage:
  python rag_retriever.py "富集度4.5%的UO2燃料棒，轻水慢化，栅距1.26cm，温度600K"
"""
import json, math, re
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
import sys as _sys
_R = HERE.parent
if str(_R) not in _sys.path:
    _sys.path.insert(0, str(_R))
import config
CORPUS = config.RAG_CORPUS

def tokenize(text):
    """Character n-grams (1..3) over CJK + alnum runs. Lowercased."""
    text = text.lower()
    tokens = []
    # keep contiguous alnum runs as whole tokens too
    for m in re.findall(r"[a-z0-9._%]+", text):
        tokens.append(m)
    # char n-grams over the whole string (catches Chinese substrings)
    chars = re.sub(r"\s+", "", text)
    for n in (1, 2, 3):
        for i in range(len(chars) - n + 1):
            tokens.append(chars[i:i+n])
    return tokens

class RagRetriever:
    def __init__(self, corpus_path=CORPUS):
        self.docs = []
        for line in Path(corpus_path).read_text(encoding="utf-8-sig").splitlines():
            if line.strip():
                self.docs.append(json.loads(line))
        self._build_index()

    def _build_index(self):
        self.doc_tokens = [tokenize(d["text"]) for d in self.docs]
        N = len(self.docs)
        df = defaultdict(int)
        for toks in self.doc_tokens:
            for t in set(toks):
                df[t] += 1
        self.idf = {t: math.log((N + 1) / (df[t] + 1)) + 1 for t in df}
        self.doc_vecs = []
        self.doc_norms = []
        for toks in self.doc_tokens:
            tf = Counter(toks)
            vec = {t: tf[t] * self.idf.get(t, 0) for t in tf}
            norm = math.sqrt(sum(v*v for v in vec.values())) or 1.0
            self.doc_vecs.append(vec)
            self.doc_norms.append(norm)

    def search(self, query, k=5):
        qtf = Counter(tokenize(query))
        qvec = {t: qtf[t] * self.idf.get(t, 0) for t in qtf}
        qnorm = math.sqrt(sum(v*v for v in qvec.values())) or 1.0
        scores = []
        for i, (dvec, dnorm) in enumerate(zip(self.doc_vecs, self.doc_norms)):
            dot = sum(qvec.get(t,0) * v for t, v in dvec.items())
            scores.append((dot / (qnorm * dnorm), i))
        scores.sort(reverse=True)
        out = []
        for score, i in scores[:k]:
            d = self.docs[i]
            out.append({"id": d["id"], "type": d["type"], "score": round(score, 4),
                        "text": d["text"], "metadata": d.get("metadata", {})})
        return out

if __name__ == "__main__":
    import sys
    q = sys.argv[1] if len(sys.argv) > 1 else "富集度4.5%的UO2燃料棒，轻水慢化，栅距1.26cm，温度600K，算k-eff"
    r = RagRetriever()
    print(f"Query: {q}\n")
    for hit in r.search(q, k=5):
        print(f"[{hit['score']:.3f}] ({hit['type']}) {hit['id']}")
        print(f"    {hit['text'][:90]}...")
        print()