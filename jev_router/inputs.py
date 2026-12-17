"""A fingerprint of everything Jev is sent beside the question."""

import hashlib
import json

from .decision import questions
from .retrieval import Knowledge


def fingerprint():
    """Changes when the routing instructions, the options, or a document changes. A recorded
    evaluation describes this router only while the fingerprint is the one it was recorded with."""
    documents = sorted(Knowledge().documents.items())
    asked = [(name, q.instructions, q.criteria) for name, q in questions(documents).items()]
    # The order of the options stays as it is sent: Jev could be sensitive to it.
    sent = json.dumps([asked, documents], ensure_ascii=False)
    return hashlib.sha256(sent.encode()).hexdigest()[:16]
