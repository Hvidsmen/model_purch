"""Reuse team inputs only after checking the current scope and closing factors."""
from hashlib import sha256
import pickle

from django.core.cache import cache
from django.urls import get_script_prefix

from base.branch_aliases import observed
from .closing_coefficient import without_correction
from .shareholder_scope import current


def read(run, query, user_id, multipliers, build, *, slice_contexts=None):
    if not run.completed_at or without_correction.get():
        return build()
    # Load the same factors used by build(), even on hits. Final distribution
    # payments are joined separately on every request.
    multipliers.load()
    scope = current.get()
    identity = (run.pk, run.completed_at, run.scenario, run.as_of, run.quarters,
                run.metadata.get('report_read_models_version'), run.metadata.get('period_facts_version'),
                user_id, scope.cache_identity() if scope else None, get_script_prefix(),
                query.urlencode(), slice_contexts, multipliers.mode, multipliers.values, multipliers.details,
                multipliers.templates)
    key = 'team-inputs-v1:' + sha256(pickle.dumps(identity)).hexdigest()
    saved = cache.get(key)
    names = observed.get()
    if saved is not None:
        data, aliases = saved
        if names is not None:
            names.update(aliases)
        return data

    # Replay the same privacy observations on cached and uncached requests.
    aliases = set()
    token = observed.set(aliases)
    try:
        data = build()
    finally:
        observed.reset(token)
        if names is not None:
            names.update(aliases)
    if len(pickle.dumps((data, aliases))) < 950_000:
        cache.set(key, (data, aliases), timeout=300)
    return data
