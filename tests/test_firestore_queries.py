"""Firestore queries must not need composite indexes: the project has none, and such queries fail with 500."""
from types import SimpleNamespace

from hub.ledger import FirestoreLedger


class _Query:
    def __init__(self, docs, filters=()):
        self.docs, self.filters = docs, filters

    def where(self, field, op, value):
        return _Query(self.docs, (*self.filters, (field, op, value)))

    def order_by(self, *a, **k):
        if any(op != "==" for _, op, _ in self.filters) and any(op == "==" for _, op, _ in self.filters):
            raise AssertionError("equality + range + order_by needs a composite index")
        return self

    def limit(self, n):
        return self

    def stream(self):
        ops = {"==": lambda a, b: a == b, ">": lambda a, b: a > b}
        return [SimpleNamespace(to_dict=lambda d=d: d) for d in self.docs
                if all(ops[op](d.get(f), v) for f, op, v in self.filters)]


def _ledger(collections):
    ledger = FirestoreLedger.__new__(FirestoreLedger)
    ledger._db = SimpleNamespace(collection=lambda name: _Query(collections[name]))
    return ledger


def test_sweep_events_and_node_audit_need_no_composite_index():
    events = [{"sweep_id": "s", "seq": n} for n in (3, 1, 2)] + [{"sweep_id": "other", "seq": 9}]
    audit = [{"node_id": "a", "seq": 2}, {"node_id": "b", "seq": 3}, {"node_id": "a", "seq": 5}]
    ledger = _ledger({"sweep_events": events, "audit": audit})
    assert [e["seq"] for e in ledger.list_sweep_events("s", after=1)] == [2, 3]
    assert [e["seq"] for e in ledger.list_audit(after=0, node_id="a")] == [2, 5]
