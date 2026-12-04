"""
Author: Belqis Wahidi

KnowledgeRetriever: finds approved help articles that match a customer question.

Hybrid lexical retrieval with scikit-learn, combining two signals:

* Phrase match: the question is compared with every article title and example question using
  character n-gram TF-IDF. Character n-grams tolerate different word forms and typos
  ("returning" vs "return", "backordered" vs "backorder"). An article's phrase score is its
  best-matching phrase.
* Article match: the question is compared with the whole article (title, example questions,
  and body) using stemmed word TF-IDF, which rewards questions that use the article's
  vocabulary even when no example question is close.

The relevance score is the average of the two, between 0.0 and 1.0. On our held-out set this
raised top-1 accuracy from 74% (Alpha, word TF-IDF on phrases only) to 86%; see docs/ai.md.

Only approved articles are ever indexed, and an empty list is returned when nothing matches,
so the AI never makes up an answer.
"""

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from sklearn.feature_extraction.text import ENGLISH_STOP_WORDS, TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

PHRASE_WEIGHT = 0.5
ARTICLE_WEIGHT = 0.5
_WORD = re.compile(r"(?u)\b\w+\b")
_SUFFIXES = ("ings", "ing", "edly", "ed", "ies", "es", "s", "ly")


@dataclass(frozen=True)
class Article:
    article_id: str
    title: str
    body: str
    questions: tuple[str, ...] = field(default_factory=tuple)
    category: str = "general"


@dataclass(frozen=True)
class KnowledgeMatch:
    article_id: str
    title: str
    excerpt: str
    relevance_score: float
    category: str = "general"
    # The two signals behind relevance_score, kept for confidence calibration.
    phrase_score: float = 0.0
    article_score: float = 0.0
    query_terms: int = 0


def stem(word: str) -> str:
    """A light suffix stripper: 'returning' -> 'return', 'policies' -> 'policy'."""
    for suffix in _SUFFIXES:
        if len(word) > len(suffix) + 2 and word.endswith(suffix):
            return word[:-3] + "y" if suffix == "ies" else word[: -len(suffix)]
    return word


def stemmed_terms(text: str) -> list[str]:
    """Stemmed words without stop words, plus adjacent-word pairs."""
    tokens = [stem(token) for token in _WORD.findall(text.lower())]
    tokens = [token for token in tokens if token not in ENGLISH_STOP_WORDS]
    return tokens + [f"{a} {b}" for a, b in zip(tokens, tokens[1:], strict=False)]


def load_articles_json(path: str | Path) -> list[Article]:
    """Read articles from the knowledge base JSON file (data/knowledge_base.json)."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return [
        Article(
            article_id=item["article_id"],
            title=item["title"],
            body=item["body"],
            questions=tuple(item.get("questions", [])),
            category=item.get("category", "general"),
        )
        for item in data["articles"]
    ]


class KnowledgeRetriever:
    """Searches the approved knowledge base with hybrid TF-IDF retrieval."""

    def __init__(self, articles: Iterable[Article], min_score: float = 0.1) -> None:
        articles = list(articles)
        if not articles:
            raise ValueError("The knowledge base must contain at least one article.")
        self._articles = {article.article_id: article for article in articles}
        self._order = [article.article_id for article in articles]
        self._min_score = min_score

        # One row per indexed phrase, remembering which article each row belongs to.
        phrases: list[str] = []
        owners: list[int] = []
        for index, article in enumerate(articles):
            for phrase in (article.title, *article.questions):
                phrases.append(phrase)
                owners.append(index)
        self._phrase_owner = np.array(owners)
        documents = [f"{a.title} {' '.join(a.questions)} {a.body}" for a in articles]

        self._phrase_vectorizer = TfidfVectorizer(
            analyzer="char_wb", ngram_range=(3, 5), sublinear_tf=True
        )
        self._article_vectorizer = TfidfVectorizer(analyzer=stemmed_terms, sublinear_tf=True)
        corpus = phrases + documents
        self._phrase_vectorizer.fit(corpus)
        self._article_vectorizer.fit(corpus)
        self._phrase_matrix = self._phrase_vectorizer.transform(phrases)
        self._article_matrix = self._article_vectorizer.transform(documents)

    @classmethod
    def from_json(cls, path: str | Path) -> "KnowledgeRetriever":
        return cls(load_articles_json(path))

    @property
    def article_count(self) -> int:
        return len(self._articles)

    def articles(self) -> list[Article]:
        return list(self._articles.values())

    def get_article(self, article_id: str) -> Article | None:
        return self._articles.get(article_id)

    def _signals(self, query: str) -> tuple[np.ndarray, np.ndarray, int]:
        """Phrase and article scores for every article, plus the number of known terms."""
        article_vector = self._article_vectorizer.transform([query])
        empty = np.zeros(len(self._order))
        if article_vector.nnz == 0:
            # None of the meaningful words in the question appear in the knowledge base.
            return empty, empty, 0

        phrase_scores = cosine_similarity(
            self._phrase_vectorizer.transform([query]), self._phrase_matrix
        )[0]
        best_phrase = np.zeros(len(self._order))
        np.maximum.at(best_phrase, self._phrase_owner, phrase_scores)
        article_scores = cosine_similarity(article_vector, self._article_matrix)[0]
        return best_phrase, article_scores, int(article_vector.nnz)

    def scores(self, query: str) -> np.ndarray:
        """Relevance score of every article for the query, in index order."""
        phrase, article, _ = self._signals(query)
        return PHRASE_WEIGHT * phrase + ARTICLE_WEIGHT * article

    def search(self, query: str, top_k: int = 5) -> list[KnowledgeMatch]:
        if top_k < 1:
            raise ValueError("top_k must be at least 1.")
        phrase_scores, article_scores, terms = self._signals(query)
        scores = PHRASE_WEIGHT * phrase_scores + ARTICLE_WEIGHT * article_scores
        matches = []
        for index in np.argsort(-scores, kind="stable")[:top_k]:
            score = float(scores[index])
            if score < self._min_score:
                break
            article = self._articles[self._order[index]]
            matches.append(
                KnowledgeMatch(
                    article_id=article.article_id,
                    title=article.title,
                    excerpt=article.body[:200],
                    relevance_score=round(min(score, 1.0), 4),
                    category=article.category,
                    phrase_score=round(float(phrase_scores[index]), 4),
                    article_score=round(float(article_scores[index]), 4),
                    query_terms=terms,
                )
            )
        return matches
