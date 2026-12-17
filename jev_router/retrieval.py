import math
import re
from collections import Counter
from importlib.resources import files

STOP = {"the", "a", "an", "is", "are", "to", "of", "in", "how", "do", "i", "this", "what"}


def terms(text):
    return Counter(w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in STOP)


class Knowledge:
    """Small, local lexical retriever; no embeddings or network ingestion."""

    def __init__(self):
        root = files("jev_router").joinpath("knowledge")
        self.documents = {
            p.name: p.read_text(encoding="utf-8") for p in root.iterdir() if p.name.endswith(".md")
        }
        # The documents do not change while the process runs, so they are counted once.
        self.index = {name: terms(text) for name, text in self.documents.items()}
        self.lengths = {
            name: sum(v * v for v in words.values()) for name, words in self.index.items()
        }

    def search(self, question, limit=3):
        query = terms(question)
        length = sum(v * v for v in query.values())
        results = []
        for name, words in self.index.items():
            # A Counter gives 0 for a word it lacks, without adding it.
            dot = sum(v * words[k] for k, v in query.items())
            if dot:
                score = round(dot / math.sqrt(length * self.lengths[name]), 4)
                results.append({"id": name, "text": self.documents[name], "lexical_score": score})
        return sorted(results, key=lambda r: (-r["lexical_score"], r["id"]))[:limit]
