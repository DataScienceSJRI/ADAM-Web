"""In-memory, typo-tolerant search over every name of every recipe.

No database or framework code here: build a SearchIndex from plain rows and call
search(). services/recipe_search.py loads the rows and keeps the index fresh.

How a query is matched:
  1. Names and query are folded, so spelling variants of romanised Indian words
     (idly/idli, sambhar/sambar, biryani/biriyani) become the same text.
  2. Each query word is matched against the vocabulary of name words: exactly, as
     the start of a word, or with one or two typos.
  3. A name scores by how well its words match and how much of it the query
     explains. A recipe scores by its best name, plus a bonus when its own title
     matches, so an alternate name only wins when the titles cannot.
"""
import math
import re
import unicodedata
from bisect import bisect_left
from typing import Iterable, Optional

import numpy as np
from rapidfuzz import fuzz, process
from rapidfuzz.distance import OSA

_NOT_WORD = re.compile(r"\brecipes?\b|[^a-z0-9]+")
_ASPIRATE = re.compile(r"([bdgjkpt])h")
_DOUBLE = re.compile(r"([a-z])\1+")
_LETTERS = str.maketrans("wyz", "vij")
# Common misspellings (after folding) that the rules above do not bring together.
_SPELLINGS = {"paner": "panir"}

# How much one query word is worth, by the way it matched.
_EXACT, _PREFIX, _ONE_TYPO, _TWO_TYPOS, _PREFIX_TYPO = 1.0, 0.85, 0.7, 0.5, 0.55

_SOURCE_BONUS = {"main": 0.25, "original": 0.15, "alternate": 0.0}
# Every query word is in the recipe's own title, spelled as typed or nearly so.
_TITLE_BONUS, _TITLE_TYPO_BONUS = 0.6, 0.1
_CLOSE_ENOUGH = 70  # last resort: how alike a whole name must be, out of 100
# The imported US foods rank below Indian recipes, and their generated names are the noisiest.
_IMPORTED, _IMPORTED_ALTERNATE = 0.15, 0.3
_FEW = 5  # with fewer full matches than this, also offer recipes matching most words
_PARTIAL = 20  # how many of those
_PHRASE_BONUS = 0.1  # the title holds the words together, in the order typed


def plain(text: str) -> list:
    """The words of a name or a query, lower case and without punctuation."""
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()
    return _NOT_WORD.sub(" ", text).split()


def fold(text: str) -> str:
    """The spelling-neutral form of a name or a query."""
    words = []
    for word in plain(text):
        word = _ASPIRATE.sub(r"\1", word).replace("ee", "i").replace("oo", "u").translate(_LETTERS)
        word = word.replace("ck", "k")  # chicken/chiken
        word = _DOUBLE.sub(r"\1", word)
        if len(word) >= 4 and word.endswith(("ai", "ei")):
            # dosai/dosa, vadai/vada; chutney/chutni
            word = word[:-2] + ("a" if word.endswith("ai") else "i")
        if len(word) >= 6 and word.endswith("ete"):
            word = word[:-1]  # omelette/omelet
        words.append(_SPELLINGS.get(word, word))
    return " ".join(words)


class SearchIndex:
    def __init__(
        self,
        recipes: Iterable[tuple],
        other_names: Iterable[tuple],
        relevance: Optional[dict] = None,
    ):
        """recipes: (code, main_name, category). other_names: (code, name, source),
        source being "original" or "alternate". relevance: code -> curated order,
        smaller first. Only codes present in `recipes` are searchable."""
        relevance = relevance or {}
        recipes = sorted((r for r in recipes if (r[1] or "").strip()), key=lambda r: r[0])
        self.codes = [r[0] for r in recipes]
        self.names = [r[1].strip() for r in recipes]
        self.categories = [r[2] for r in recipes]
        self.row_of = {code: i for i, code in enumerate(self.codes)}
        n_recipes = len(recipes)

        per_recipe = [[(self.names[i], "main")] for i in range(n_recipes)]
        for code, name, source in other_names:
            i = self.row_of.get(code)
            if i is not None and name and name.strip():
                per_recipe[i].append((name.strip(), source))

        # Name entries, grouped by recipe so a recipe's best name is one reduceat.
        texts, keys, owners, bonus, sizes = [], [], [], [], []
        starts = []
        for i, entries in enumerate(per_recipe):
            seen = set()
            starts.append(len(texts))
            for name, source in entries:
                key = fold(name)
                if source != "main" and (not key or key in seen):
                    continue
                seen.add(key)
                texts.append(name)
                keys.append(key)
                owners.append(i)
                penalty = 0.0
                if self.codes[i].startswith("USDA"):
                    penalty = _IMPORTED_ALTERNATE if source == "alternate" else _IMPORTED
                bonus.append(_SOURCE_BONUS.get(source, 0.0) - penalty)
                sizes.append(max(1, key.count(" ") + 1))
        self.texts = texts
        self.keys = keys
        self.n = len(texts)
        self.owner = np.array(owners, dtype=np.int32)
        self.starts = np.array(starts, dtype=np.int64)
        self.bonus = np.array(bonus, dtype=np.float32)
        self.size = np.array(sizes, dtype=np.float32)
        self.is_primary = np.zeros(self.n, dtype=bool)
        self.is_primary[self.starts] = True
        # An exact or leading match on a generated name counts for less than on the main one.
        self.weight = np.where(self.is_primary, 1.0, 0.4).astype(np.float32)

        # Vocabulary (sorted) with postings in one flat array, so that all words
        # starting with a prefix are one contiguous slice.
        postings: dict = {}
        for name_id, key in enumerate(keys):
            for word in set(key.split()) | set(plain(texts[name_id])):
                postings.setdefault(word, []).append(name_id)
        self.words = sorted(postings)
        self.word_start = np.zeros(len(self.words) + 1, dtype=np.int64)
        flat = []
        for w, word in enumerate(self.words):
            flat.extend(postings[word])
            self.word_start[w + 1] = len(flat)
        self.postings = np.array(flat, dtype=np.int32)
        self.word_id = {word: w for w, word in enumerate(self.words)}
        self._prefixes = {}  # length -> vocabulary cut to that length, built on demand

        # Whole-name lookups: names in key order, for "starts with the query".
        order = sorted(range(self.n), key=keys.__getitem__)
        self.sorted_keys = [keys[i] for i in order]
        self.sorted_ids = np.array(order, dtype=np.int32)
        self.titles = [f" {keys[i]} " for i in starts]

        # Tie-breaks between equally good recipes.
        self.relevance = np.array([relevance.get(c, math.inf) for c in self.codes])
        by_name = sorted(range(n_recipes), key=lambda i: (len(self.names[i]), self.names[i].lower()))
        self.name_rank = np.empty(n_recipes, dtype=np.int32)
        self.name_rank[by_name] = np.arange(n_recipes, dtype=np.int32)
        for length in range(3, 13):
            self._cut(length)

    # -- matching one word ----------------------------------------------

    def _cut(self, length: int) -> list:
        if length not in self._prefixes:
            self._prefixes[length] = [w[:length] for w in self.words]
        return self._prefixes[length]

    def _slice(self, w: int) -> np.ndarray:
        return self.postings[self.word_start[w]:self.word_start[w + 1]]

    def _near(self, token: str, choices: list, limit: int) -> list:
        """(vocabulary id, edit distance) for choices within `limit` edits."""
        hits = process.extract(token, choices, scorer=OSA.distance, score_cutoff=limit, limit=None)
        return [(w, int(d)) for _, d, w in hits]

    def _match_word(self, token: str, typed: str, typos: bool = True) -> np.ndarray:
        """Per name, the best weight with which any of its words matches `token`,
        the folded form of what was `typed`."""
        out = np.zeros(self.n, dtype=np.float32)
        lo = bisect_left(self.words, token)
        hi = bisect_left(self.words, token + "\x7f")
        exact = self.word_id.get(token)
        found = hi > lo

        # Weakest first: a later, stronger match overwrites an earlier one.
        # A short word that is spelled right is not also treated as a typo.
        if typos and (len(token) >= 5 or (len(token) == 4 and not found)):
            limit = 1 if len(token) < 6 else 2
            near = self._near(token, self.words, limit)
            # A mistyped word that is not finished yet: compare with word beginnings.
            partial = []
            if len(token) >= 5 and not found:
                partial = self._near(token, self._cut(min(len(token), 12)), 1)
            for w, _ in partial:
                out[self._slice(w)] = _PREFIX_TYPO
            for w, d in sorted(near, key=lambda h: -h[1]):
                if d:
                    out[self._slice(w)] = _ONE_TYPO if d == 1 else _TWO_TYPOS
        if hi > lo:
            out[self.postings[self.word_start[lo]:self.word_start[hi]]] = _PREFIX
        if typed != token:
            start = bisect_left(self.words, typed)
            end = bisect_left(self.words, typed + "\x7f")
            if end > start:
                ids = self.postings[self.word_start[start]:self.word_start[end]]
                out[ids] = np.maximum(out[ids], _PREFIX)
        if exact is not None:
            out[self._slice(exact)] = _EXACT
        return out

    def _variants(self, tokens: list) -> list:
        """The query as typed, plus words split or joined where the vocabulary says so."""
        variants = [tokens]
        for i in range(len(tokens) - 1):
            joined = fold(tokens[i] + tokens[i + 1])
            if joined in self.word_id:
                variants.append(tokens[:i] + [joined] + tokens[i + 2:])
        for i, token in enumerate(tokens):
            if token in self.word_id or len(token) < 6:
                continue
            for cut in range(3, len(token) - 2):
                if token[:cut] in self.word_id and token[cut:] in self.word_id:
                    variants.append(tokens[:i] + [token[:cut], token[cut:]] + tokens[i + 1:])
                    break
        return variants

    # -- the query ----------------------------------------------------------

    def _score_names(self, tokens: list, cache: dict, typed: dict, needed: int) -> np.ndarray:
        total = np.zeros(self.n, dtype=np.float32)
        covered = np.zeros(self.n, dtype=np.int8)
        weights = 0.0
        for token in tokens:
            if token not in cache:
                # A word made by joining or splitting is already a known word: no typos.
                # "" in typed means the whole query is a known name: not a typo either.
                cache[token] = self._match_word(token, typed.get(token, token), token in typed and "" not in typed)
            matched = cache[token] > 0
            rarity = math.log(1 + self.n / (1 + np.count_nonzero(matched)))
            total += cache[token] * rarity
            weights += rarity
            covered += matched
        mask = covered >= needed
        score = total / weights * 1.5
        score += 0.35 * np.minimum(len(tokens) / self.size, 1.0)
        score += self.bonus
        # The name starts with what was typed, or is exactly it.
        text = " ".join(tokens)
        lo = bisect_left(self.sorted_keys, text)
        hi = bisect_left(self.sorted_keys, text + "\x7f")
        if hi > lo:
            ids = self.sorted_ids[lo:hi]
            score[ids] += 0.3 * self.weight[ids]
            end = bisect_left(self.sorted_keys, text + "\x00", lo, hi)
            ids = self.sorted_ids[lo:end]
            score[ids] += 0.9 * self.weight[ids]
        score[~mask] = 0.0
        return score

    def _score_short(self, text: str) -> np.ndarray:
        """One or two letters: the start of a word in a main name, nothing fuzzier."""
        score = np.zeros(self.n, dtype=np.float32)
        lo = bisect_left(self.words, text)
        hi = bisect_left(self.words, text + "\x7f")
        ids = self.postings[self.word_start[lo]:self.word_start[hi]]
        score[ids] = 1.0
        score[~self.is_primary] = 0.0
        lo = bisect_left(self.sorted_keys, text)
        hi = bisect_left(self.sorted_keys, text + "\x7f")
        ids = self.sorted_ids[lo:hi]
        score[ids[self.is_primary[ids]]] += 0.3
        return score

    def _score_whole(self, text: str) -> np.ndarray:
        """Too garbled to match word by word: the names most alike as a whole."""
        score = np.zeros(self.n, dtype=np.float32)
        for _, ratio, i in process.extract(
            text, self.keys, scorer=fuzz.ratio, score_cutoff=_CLOSE_ENOUGH, limit=50
        ):
            score[i] = ratio / 100 + self.bonus[i]
        return score

    def search(
        self,
        query: str,
        allowed: Optional[np.ndarray] = None,
        offset: int = 0,
        limit: int = 20,
    ) -> tuple:
        """(total, [(code, main_name, category, matched_name)]) best first.
        matched_name is the other name that found the recipe, or None when the
        title already explains the match.
        allowed: boolean array over recipes (see mask()); None searches all."""
        text = fold(query[:100])
        tokens = text.split()[:8]
        typed = dict(zip(tokens, plain(query[:100])))
        if not tokens:
            return 0, []
        cache: dict = {}
        variants = []
        if len(text) <= 2:
            names = self._score_short(text)
        else:
            variants = self._variants(tokens)
            at = bisect_left(self.sorted_keys, text)
            if at < self.n and self.sorted_keys[at] == text:
                typed[""] = ""

            def scored(share):
                return np.maximum.reduce([
                    self._score_names(v, cache, typed, max(1, round(len(v) * share))) for v in variants
                ])

            # "khara bath" that is also known as one word, "kharabath", is one name:
            # its halves then count only as whole words, not as "karate batate".
            compound = any(
                self._score_names(v, cache, typed, len(v)).any()
                for v in variants if len(v) < len(tokens)
            )
            if compound:
                for token in tokens:
                    cache[token] = np.zeros(self.n, dtype=np.float32)
                    if token in self.word_id:
                        cache[token][self._slice(self.word_id[token])] = _EXACT
            names = scored(1.0)
            full = np.maximum.reduceat(names, self.starts) > 0
            if np.count_nonzero(full) < _FEW and len(tokens) > 1 and not compound:
                partial = scored(0.6)
                extra = np.maximum.reduceat(partial, self.starts)
                extra[full] = 0.0
                # Only the closest few: one common word alone matches hundreds.
                keep = np.argsort(-extra, kind="stable")[:_PARTIAL]
                wanted = full.copy()
                wanted[keep[extra[keep] > 0]] = True
                sizes = np.diff(np.append(self.starts, self.n))
                names = np.where(np.repeat(wanted, sizes), np.maximum(names, partial), 0.0).astype(np.float32)
        best = np.maximum.reduceat(names, self.starts)
        if variants and not best.any():
            names = self._score_whole(text)
            best = np.maximum.reduceat(names, self.starts)
        # How well the title itself holds every word typed: the worst word decides.
        strength = np.zeros(len(self.codes), dtype=np.float32)
        for variant in variants:
            worst = np.minimum.reduce([cache[token][self.starts] for token in variant])
            strength = np.maximum(strength, worst)
        if not variants:
            strength = names[self.starts].copy()
        titled = strength > 0
        bonus = np.where(strength >= _PREFIX, _TITLE_BONUS, np.where(titled, _TITLE_TYPO_BONUS, 0.0))
        best = best + bonus * (best > 0)
        if len(tokens) > 1:
            if variants:
                best = best + 1.0 * (full & (best > 0))  # full matches stay above partial ones
            phrase = f" {text}"
            for i in np.flatnonzero(best > 0):
                if phrase in self.titles[i]:
                    best[i] += _PHRASE_BONUS
        if allowed is not None:
            best = np.where(allowed, best, 0.0)
        hits = np.flatnonzero(best > 0)
        if not hits.size:
            return 0, []
        # Scores within a tenth count as equal, so the curated order can decide.
        order = np.lexsort((self.name_rank[hits], self.relevance[hits], -np.round(best[hits], 1)))
        page = []
        for i in hits[order[offset:offset + limit]]:
            first = self.starts[i]
            last = self.starts[i + 1] if i + 1 < len(self.starts) else self.n
            matched = None
            if not titled[i]:
                matched = self.texts[first + int(np.argmax(names[first:last]))]
                if matched.lower() == self.names[i].lower():
                    matched = None
            page.append((self.codes[i], self.names[i], self.categories[i], matched))
        return int(hits.size), page

    def mask(self, codes: Optional[set] = None, categories: Optional[set] = None,
             excluded: Optional[set] = None) -> np.ndarray:
        """Which recipes a search may return."""
        out = np.ones(len(self.codes), dtype=bool)
        if codes is not None:
            out &= np.fromiter((c in codes for c in self.codes), bool, len(self.codes))
        if categories is not None:
            out &= np.fromiter((c in categories for c in self.categories), bool, len(self.codes))
        if excluded:
            out &= np.fromiter((c not in excluded for c in self.codes), bool, len(self.codes))
        return out
