"""
Full-text search over items.

Every item keeps two generated columns, refreshed by Postgres on every save:
`search_text` (everything searchable, lowercased and without accents, with
a trigram index) to find matches, and `search_vector` (the same words,
weighted: title, then link and file details, then the body) to rank them.

Items with every word of the query come first, then items with only some of
them, ranked by how many. A word that appears nowhere as written is taken for
a typo and matches similar words instead (only for longer words). Then
matches on the title rank first; typos rank below exact words. Items that
only match through typos, without every word or a close meaning, come last.

Items close in meaning match too, without sharing a word ("trip to Paris"
finds "Vacaciones en Francia"), through the vectors of their chunks (see
`embeddings`). The longer the query, the more meaning counts: one word goes
mostly by its matches, a sentence mostly by what it means. Items with every
word still come first. Without an embedder, search goes by words alone.
"""

import re

from django.contrib.postgres.search import (
    SearchQuery,
    SearchRank,
    SearchVector,
    TrigramWordSimilarity,
)
from django.db import connection
from django.db.models import (
    Case,
    F,
    FloatField,
    Func,
    Min,
    Q,
    TextField,
    Value,
    When,
)
from django.db.models.fields.json import KeyTextTransform
from django.db.models.functions import Coalesce, Concat, Greatest, Least, Lower
from pgvector.django import CosineDistance

from . import embedder

# Mixed languages: no stemming, so Spanish and English words both match.
CONFIG = "simple"
# Link previews and uploads.
METADATA_KEYS = ("title", "description", "site_name", "author", "filename", "final_url")
# Shorter words only match as written: a typo leaves too little to go on.
TYPO_MIN_LENGTH = 4
# How close a word has to be to count as a typo (pg_trgm's default is 0.6,
# which misses common ones like "mardown").
TYPO_THRESHOLD = "0.5"
# How close in meaning (cosine similarity) a chunk has to be for its item to
# match. With this model unrelated texts score ~0.2 and related ones 0.5+.
MEANING_THRESHOLD = 0.35
MEANING_LIMIT = 50
# Shorter words ("a", "to", "de") are in almost everything: they only make a
# match when every word is there, and never add to the rank.
PARTIAL_MIN_LENGTH = 3


# nosemgrep: extends-custom-expression -- a fixed SQL function, no user input
class Unaccent(Func):
    """`unaccent()`, wrapped as immutable so generated columns can use it."""

    function = "brain_unaccent"
    output_field = TextField()


def _joined(*expressions):
    parts = []
    for expression in expressions:
        parts += [Coalesce(expression, Value(""), output_field=TextField()), Value(" ")]
    return Concat(*parts[:-1], output_field=TextField())


def _details():
    return _joined("url", *(KeyTextTransform(key, "metadata") for key in METADATA_KEYS))


def search_text():
    return Lower(Unaccent(_joined("title", _details(), "body")))


def search_vector():
    return (
        SearchVector(Unaccent("title"), config=CONFIG, weight="A")
        + SearchVector(Unaccent(_details()), config=CONFIG, weight="B")
        + SearchVector(Unaccent("body"), config=CONFIG, weight="C")
    )


def normalize(text):
    """The query as `search_text` stores words: lowercase, no accents."""
    with connection.cursor() as cursor:
        # The threshold is set here, on the connection that runs the search.
        cursor.execute(
            "SELECT lower(brain_unaccent(%s)), "
            "set_config('pg_trgm.word_similarity_threshold', %s, false)",
            [text, TYPO_THRESHOLD],
        )
        return cursor.fetchone()[0]


def find(items, text, *, normalized=None):
    """
    `items` matching `text`, annotated with `rank` (higher is better): the
    number of longer words that match, plus a relevance score below 1, plus
    how close the item is in meaning. Items that only match through typos
    rank below 0.

    Also annotated with `score`: the rank over the number of longer words,
    from 0 to 1, so it means the same for any query. 1 is every word there
    (or a passage with all of them, or a meaning as close); 0 is only typos.
    """
    # Imported here because Item uses the search expressions above in its model.
    from .passage_search import matching_passages

    query = normalize(text) if normalized is None else normalized
    if not query.strip():
        return items.none().annotate(rank=Value(0.0), score=Value(0.0))
    close = _close_in_meaning(items, text)
    passage_hit = Q(pk__in=matching_passages(items, query).order_by().values("item_id"))
    every, some, matched = Q(), Q(pk__in=list(close)), Value(0.0)
    exact, typos, longer = Q(pk__in=[]), False, 0
    for term in query.split():
        match = Q(search_text__contains=term)
        # Similar words only stand in for one that isn't there: "paris"
        # shouldn't bring up "parts" when there are notes about Paris.
        typo = (
            len(term) >= TYPO_MIN_LENGTH
            and not items.filter(match).exists()
            and not matching_passages(items, term).exists()
        )
        if typo:
            match = Q(search_text__trigram_word_similar=term)
            typos = True
        every &= match
        if len(term) >= PARTIAL_MIN_LENGTH:
            some |= match
            longer += 1
            matched += Case(
                When(match, then=1.0), default=0.0, output_field=FloatField()
            )
            if not typo:
                exact |= match
    items = items.filter(every | some | passage_hit)
    # A similar word alone is a weak guess ("paris" for "para"): below every
    # item that has a word as written or a close meaning.
    penalty = Value(0.0)
    if typos:
        guess = ~every & ~exact
        if close:
            guess &= ~Q(pk__in=list(close))
        penalty = Case(
            When(guess, then=Value(longer + 1.0)),
            default=0.0,
            output_field=FloatField(),
        )
    # Word prefixes, so a word being typed already ranks its matches.
    prefixes = " | ".join(f"{word}:*" for word in re.findall(r"\w+", query))
    relevance = TrigramWordSimilarity(Value(query), "search_text") * 0.1
    if prefixes:
        tsquery = SearchQuery(prefixes, config=CONFIG, search_type="raw")
        relevance += SearchRank(F("search_vector"), tsquery)
    meaning = Case(
        *(When(pk=pk, then=Value(closeness)) for pk, closeness in close.items()),
        default=0.0,
        output_field=FloatField(),
    )
    # The closest meaning counts like all the (longer) words but half of one:
    # above most partial matches of a sentence, below matches of every word.
    weight = max(longer - 0.5, 0.5)
    # Squeezed below 1, so one more matching word always ranks higher.
    metadata_rank = matched + F("relevance") / (F("relevance") + 1.0)
    metadata_rank += meaning * weight - penalty
    # An actual passage containing every word ranks with other full matches,
    # including when the filename bears no relation to the words in the file.
    items = items.annotate(relevance=relevance).annotate(
        rank=Case(
            When(passage_hit, then=Greatest(metadata_rank, Value(longer + 0.15))),
            default=metadata_rank,
            output_field=FloatField(),
        )
    )
    full = Value(float(max(longer, 1)))
    return items.annotate(
        score=Least(Greatest(F("rank") / full, Value(0.0)), Value(1.0))
    )


def _close_in_meaning(items, text):
    """
    `{item id: closeness}` for the items whose text means something like
    `text`, by their closest chunk: from 0 (at the threshold) to 1.
    """
    vector = embedder.query_vector(text)
    if vector is None:
        return {}
    close = (
        items.annotate(distance=Min(CosineDistance("chunks__embedding", vector)))
        .filter(distance__lt=1 - MEANING_THRESHOLD)
        .order_by("distance")
        .values_list("id", "distance")[:MEANING_LIMIT]
    )
    return {
        item_id: (1 - distance - MEANING_THRESHOLD) / (1 - MEANING_THRESHOLD)
        for item_id, distance in close
    }
