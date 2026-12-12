"""Shared commands reuse each original Plan model and its recurrence identity."""


from argus.domain.planning import debt_model, goal_model, model, storage

from . import planning_store as store


def occurrence_rows(kind, body, links, end):
    if kind == "budget":
        return {}
    state = storage.empty()
    state[store.table(kind)[1]][body["id"]] = body | {"archived": False}
    state["links"] = links
    resolver = {
        "bill": model.occurrences,
        "goal": goal_model.occurrences,
        "debt": debt_model.occurrences,
    }[kind]
    return resolver(state, end)
