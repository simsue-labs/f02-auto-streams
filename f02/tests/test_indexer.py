"""Tests for the reference indexer (RFP 5, M3).

Two kinds of test here:

* **decode and refusal** — the code must read the real event shapes and refuse a
  log that lies about itself, naming the reason;
* **same answer under hostile delivery** — shuffled, paged, duplicated and
  re-orged logs must rebuild the same attribution. An indexer whose output
  depends on arrival order cannot be the arbiter the RFP asks for.
"""

from __future__ import annotations

import json
import random
import unittest

from f02.indexer.attrib import (Params, StreamBinding, allocate_by_owner,
                                attribute_logs, attributed_logs, weights)
from f02.indexer.demo import run
from f02.indexer.events import (ATTRIBUTED_TOPIC, RAIL_SETTLED_TOPIC, LogError,
                                RailCreated, RailSettled, decode_log, encode_log)
from f02.indexer.fixtures import PAYMENTS, default_chain
from f02.indexer.keccak import keccak256, topic0
from f02.indexer.railmap import RailRegistry
from f02.indexer.replay import LogStore
from f02.sim.fixed import SCALE
from f02.sim.mechanism import OPEN_SLOTS, Stream, StreamTable


class Keccak(unittest.TestCase):
    def test_vectors(self):
        self.assertEqual(keccak256(b"").hex(),
                         "c5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470")
        self.assertEqual(topic0("Transfer(address,address,uint256)"),
                         "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef")

    def test_topic0_is_signature_hash(self):
        # If this changed, no real Filecoin Pay log would decode.
        self.assertEqual(RAIL_SETTLED_TOPIC,
                         topic0("RailSettled(uint256,uint256,uint256,uint256,uint256,uint256)"))
        self.assertEqual(ATTRIBUTED_TOPIC,
                         topic0("Attributed(uint256,address,address,uint256,uint256,uint256)"))


class Decoding(unittest.TestCase):
    def setUp(self):
        self.chain = default_chain(history_days=10)
        self.created = [l for l in self.chain.logs
                        if l["topics"][0] == topic0(
                            "RailCreated(uint256,address,address,address,address,address,address,uint256)")][0]
        self.settled = [l for l in self.chain.logs if l["topics"][0] == RAIL_SETTLED_TOPIC][0]

    def test_round_trip_created(self):
        ev = decode_log(self.created)
        self.assertIsInstance(ev, RailCreated)
        self.assertEqual(ev.rail_id, 1001)
        self.assertEqual(encode_log(ev)["data"], self.created["data"])
        self.assertEqual(encode_log(ev)["topics"], self.created["topics"])

    def test_round_trip_settled(self):
        ev = decode_log(self.settled)
        self.assertIsInstance(ev, RailSettled)
        ev.assert_splits()
        self.assertEqual(encode_log(ev)["data"], self.settled["data"])

    def test_bad_split_is_refused(self):
        bad = dict(self.settled)
        words = [1_000, 900, 50, 40, 100]           # 1000 != 900 + 50 + 40
        bad["data"] = "0x" + "".join(f"{w:064x}" for w in words)
        with self.assertRaises(LogError) as ctx:
            decode_log(bad)
        self.assertIn("!=", str(ctx.exception))

    def test_dirty_address_word_is_refused(self):
        bad = dict(self.created)
        bad["topics"] = list(self.created["topics"])
        bad["topics"][2] = "0x" + "ff" + self.created["topics"][2][4:]
        with self.assertRaises(LogError) as ctx:
            decode_log(bad)
        self.assertIn("dirty high bytes", str(ctx.exception))

    def test_short_data_is_refused(self):
        bad = dict(self.settled)
        bad["data"] = self.settled["data"][:-64]
        with self.assertRaises(LogError) as ctx:
            decode_log(bad)
        self.assertIn("expected 160", str(ctx.exception))

    def test_wrong_topic_count_is_refused(self):
        bad = dict(self.settled)
        bad["topics"] = self.settled["topics"] + ["0x" + "00" * 32]
        with self.assertRaises(LogError):
            decode_log(bad)

    def test_other_emitter_is_ignored(self):
        # Anyone can emit any topic; only the Payments contract's logs count.
        self.assertIsNone(decode_log(self.settled, expected_contract="0x" + "11" * 20))
        self.assertIsNotNone(decode_log(self.settled, expected_contract=PAYMENTS))

    def test_foreign_log_is_ignored(self):
        self.assertIsNone(decode_log({
            "address": PAYMENTS, "topics": ["0x" + "12" * 32], "data": "0x",
            "blockNumber": "0x1", "logIndex": "0x0", "blockHash": "0x" + "00" * 32,
            "transactionHash": "0x" + "00" * 32,
        }))


class Delivery(unittest.TestCase):
    def setUp(self):
        self.chain = default_chain(history_days=60)
        self.orders = self.chain.orders()

    def _store(self, name, contract=PAYMENTS):
        store = LogStore(contract)
        store.ingest(self.orders[name])
        return store

    def test_every_delivery_keeps_the_same_logs(self):
        a = {e.key for e in self._store("in_order").decoded()}
        for name in ("shuffled", "paged", "duplicated", "head_first"):
            self.assertEqual({e.key for e in self._store(name).decoded()}, a, name)

    def test_reingest_is_idempotent(self):
        store = self._store("in_order")
        before = len(store)
        store.ingest(self.orders["in_order"])
        self.assertEqual(len(store), before)

    def test_malformed_log_is_reported_not_dropped(self):
        store = self._store("in_order")
        self.assertEqual(len(store.rejected), 1)
        self.assertIn("!=", store.rejected[0][1])

    def test_coverage_and_gaps(self):
        store = LogStore(PAYMENTS)
        store.note_range(0, 99)
        store.note_range(200, 299)
        self.assertEqual(store.gaps(0, 299), [(100, 199)])
        store.note_range(100, 199)
        self.assertEqual(store.gaps(0, 299), [])
        self.assertEqual(store.gaps(0, 350), [(300, 350)])

    def test_snapshot_round_trip(self):
        store = self._store("duplicated")
        again = LogStore.from_json(store.to_json())
        self.assertEqual([e.key for e in again.decoded()], [e.key for e in store.decoded()])
        self.assertEqual(again.gaps(0, 10_000), store.gaps(0, 10_000))


class Reorg(unittest.TestCase):
    def setUp(self):
        self.chain = default_chain(history_days=60)

    def _result(self, store):
        registry = RailRegistry().fold(store.decoded())
        return attribute_logs(store.decoded(kind=RailSettled), registry,
                              self.chain.bindings, Params(), self.chain.at_epoch)

    def test_competing_block_is_visible_then_rolled_back(self):
        store = LogStore(PAYMENTS)
        store.ingest(self.chain.logs)
        before = {a.stream_id: a.volume_e6 for a in self._result(store).streams}

        replacement, height = self.chain.fork(tip_days=3)
        store.ingest(replacement)
        self.assertEqual(store.reorg_height(),
                         min(int(l["blockNumber"], 16) for l in replacement))

        store.rollback(height)
        store.ingest(replacement)
        after = {a.stream_id: a.volume_e6 for a in self._result(store).streams}

        # The fork dropped exactly one settlement from a stream.
        changed = [sid for sid in before if before[sid] != after[sid]]
        self.assertEqual(len(changed), 1)
        self.assertLess(after[changed[0]], before[changed[0]])
        self.assertIsNone(store.reorg_height())

    def test_rollback_forgets_only_the_tip(self):
        store = LogStore(PAYMENTS)
        store.ingest(self.chain.logs)
        n = len(store)
        dropped = store.rollback(self.chain.height(55))
        self.assertGreater(dropped, 0)
        self.assertEqual(len(store), n - dropped)
        self.assertTrue(all(e.block_number < self.chain.height(55) for e in store.decoded()))


class Registry(unittest.TestCase):
    def test_conflict_keeps_the_first_writer(self):
        chain = default_chain(history_days=10)
        store = LogStore(PAYMENTS)
        store.ingest(chain.logs)
        reg = RailRegistry().fold(store.decoded())
        self.assertTrue(reg.conflicts)
        bad_id = chain.extra["conflicts"][0]
        self.assertEqual(reg.rails[bad_id].payer, "0x" + f"{0xBAD1:040x}")

    def test_settlement_after_termination_is_skipped(self):
        chain = default_chain(history_days=200)
        store = LogStore(PAYMENTS)
        store.ingest(chain.logs)
        reg = RailRegistry().fold(store.decoded())
        # Stream 4 terminates on day 150. A settlement that claims to cover an
        # epoch past endEpoch must not be credited, whoever sent it.
        pairs_4 = next(b for b in chain.bindings if b.stream_id == 4).pairs
        rail_id = next(r for r, rail in reg.rails.items()
                       if (rail.payer, rail.validator) in pairs_4 and rail.end_epoch is not None)
        late = RailSettled(block_number=99_999, log_index=0, block_hash="0x" + "66" * 32,
                           tx_hash="0x" + "66" * 32, contract=PAYMENTS, rail_id=rail_id,
                           total_settled=10_000_000, net_payee=10_000_000,
                           operator_commission=0, network_fee=0,
                           settled_up_to=reg.rails[rail_id].end_epoch + 1)
        res = attribute_logs(store.decoded(kind=RailSettled) + [late], reg,
                             chain.bindings, Params(), chain.at_epoch)
        self.assertEqual(res.skipped.get("settled-after-termination"), 1)

    def test_unknown_rail_is_skipped_with_a_reason(self):
        chain = default_chain(history_days=10)
        store = LogStore(PAYMENTS)
        store.ingest(chain.logs)
        reg = RailRegistry().fold(store.decoded())
        extra = RailSettled(block_number=9_999, log_index=0, block_hash="0x" + "77" * 32,
                            tx_hash="0x" + "77" * 32, contract=PAYMENTS,
                            rail_id=424242, total_settled=10, net_payee=10,
                            operator_commission=0, network_fee=0, settled_up_to=chain.at_epoch)
        res = attribute_logs(store.decoded(kind=RailSettled) + [extra], reg,
                            chain.bindings, Params(), chain.at_epoch)
        self.assertEqual(res.skipped.get("unknown-rail"), 1)


class Attribution(unittest.TestCase):
    def setUp(self):
        self.chain = default_chain(history_days=120)
        self.store = LogStore(PAYMENTS)
        self.store.ingest(self.chain.logs)
        self.registry = RailRegistry().fold(self.store.decoded())
        self.params = Params()

    def _attr(self):
        return attribute_logs(self.store.decoded(kind=RailSettled), self.registry,
                              self.chain.bindings, self.params, self.chain.at_epoch)

    def test_independent_schedule_matches(self):
        res = self._attr()
        for sid, info in self.chain.extra["schedule"].items():
            if info["spec"].terminate_day is not None:
                continue
            days = [d for _, ds in info["pairs"] for d in ds
                    if d > self.chain.history_days - self.params.window_days]
            expected = sum(days) and len(days) * info["spec"].per_client_usd * 1_000_000
            self.assertEqual(res.by_id()[sid].volume_e6, expected, f"stream {sid}")

    def test_clients_and_retention(self):
        chain = default_chain(history_days=200)   # long enough to cover terminate_day=150
        store = LogStore(PAYMENTS)
        store.ingest(chain.logs)
        reg = RailRegistry().fold(store.decoded())
        res = attribute_logs(store.decoded(kind=RailSettled), reg, chain.bindings,
                             Params(), chain.at_epoch)
        s3 = res.by_id()[3]
        self.assertEqual(s3.clients, 25)
        self.assertEqual(s3.retention_bps, 10_000)
        s4 = res.by_id()[4]          # terminated: paid nothing in the active window
        self.assertGreater(s4.clients, 0)
        self.assertEqual(s4.retained, 0)

    def test_unbound_rails_are_reported_not_scored(self):
        res = self._attr()
        self.assertGreater(res.unbound_settlements, 0)
        self.assertGreater(res.unbound_volume_e6, 0)

    def test_min_ticket_prices_a_payer_out_of_the_client_count(self):
        chain = default_chain(history_days=120)
        binding = chain.bindings[0]
        params = Params(min_ticket_e6=10**15)     # $1bn ticket: nobody qualifies
        store = LogStore(PAYMENTS)
        store.ingest(chain.logs)
        reg = RailRegistry().fold(store.decoded())
        res = attribute_logs(store.decoded(kind=RailSettled), reg, [binding], params,
                             chain.at_epoch)
        self.assertEqual(res.streams[0].clients, 0)
        self.assertGreater(res.streams[0].volume_e6, 0)
        self.assertTrue(res.notes)

    def test_a_pair_cannot_serve_two_streams(self):
        chain = default_chain(history_days=10)
        a, b = chain.bindings[0], chain.bindings[1]
        clash = StreamBinding(b.stream_id, b.owner, b.pairs | a.pairs)
        store = LogStore(PAYMENTS)
        store.ingest(chain.logs)
        reg = RailRegistry().fold(store.decoded())
        with self.assertRaises(ValueError):
            attribute_logs(store.decoded(kind=RailSettled), reg, [a, clash], Params(),
                           chain.at_epoch)

    def test_order_never_changes_the_answer(self):
        base = {a.stream_id: (a.volume_e6, a.fee_e6, a.clients) for a in self._attr().streams}
        logs = self.store.decoded(kind=RailSettled)
        rng = random.Random(3)
        for _ in range(5):
            shuffled = list(logs)
            rng.shuffle(shuffled)
            got = {a.stream_id: obj for a, obj in
                   [(a, (a.volume_e6, a.fee_e6, a.clients))
                    for a in attribute_logs(shuffled, self.registry, self.chain.bindings,
                                            self.params, self.chain.at_epoch).streams]}
            self.assertEqual(got, base)

    def test_weights_stay_inside_pool_and_owner_cap(self):
        res = self._attr()
        w = weights(res, self.params)
        self.assertLessEqual(sum(w.values()), self.params.pool)
        totals: dict[str, int] = {}
        for a in res.streams:
            totals[a.owner] = totals.get(a.owner, 0) + w[a.stream_id]
        for owner, total in totals.items():
            self.assertLessEqual(total, self.params.owner_cap, owner)

    def test_attributed_logs_decode_to_pair_totals(self):
        res = self._attr()
        logs = attributed_logs(res, PAYMENTS, 500, "0x" + "aa" * 32)
        self.assertTrue(logs)
        seen = set()
        for log in logs:
            ev = decode_log(log)
            pr = res.by_id()[ev.stream_id].pairs[(ev.payer, ev.operator)]
            self.assertEqual(ev.volume_usd_e6, pr["volume_e6"])
            self.assertEqual(ev.fee_usd_e6, pr["fee_e6"])
            self.assertEqual(ev.epoch, self.chain.at_epoch)
            seen.add((ev.stream_id, ev.payer, ev.operator))
        self.assertEqual(len(seen), len(logs))


class OwnerAllocation(unittest.TestCase):
    def test_matches_the_stream_table(self):
        params = Params()
        rng = random.Random(5)
        owners = ["0xa1", "0xa1", "0xb2", "0xc3", "0xd4"]
        for _ in range(100):
            scores = {slot: rng.randrange(0, 5_000_000) for slot in OPEN_SLOTS}
            table = StreamTable()
            for slot, owner in zip(OPEN_SLOTS, owners):
                table.streams[slot] = Stream(slot=slot, stream_id=slot, owner=owner,
                                             weight=0, bond=1, entered=0)
            mine = allocate_by_owner(scores, dict(zip(OPEN_SLOTS, owners)), params)
            theirs = table.allocate(scores)
            self.assertEqual(mine, theirs)


class Demo(unittest.TestCase):
    def test_demo_runs_and_is_deterministic(self):
        a = run()
        b = run()
        self.assertEqual(json.dumps(a, sort_keys=True), json.dumps(b, sort_keys=True))
        self.assertEqual(len(a["streams"]), 5)
        self.assertTrue(a["rejected"] >= 1)
        self.assertLessEqual(sum(a["weights"].values()), SCALE * 3 // 100)


if __name__ == "__main__":
    unittest.main()


class Ticket(unittest.TestCase):
    """The arithmetic §11 of the FIP quotes, pinned so it cannot drift."""

    def test_break_even_ticket_scales_with_the_cap_value(self):
        from f02.indexer.ticket import breakeven_ticket, cap_value_per_day
        self.assertAlmostEqual(cap_value_per_day(100_000), 1_200.0)
        self.assertAlmostEqual(breakeven_ticket(100_000), 42_000.0, places=-2)
        self.assertGreater(breakeven_ticket(200_000), breakeven_ticket(100_000))

    def test_at_break_even_the_attack_earns_nothing(self):
        from f02.indexer.ticket import attack_roi, breakeven_ticket
        roi = attack_roi(100_000, 1_000, breakeven_ticket(100_000))
        self.assertAlmostEqual(roi["profit_usd_per_day"], 0.0, places=1)
        self.assertAlmostEqual(roi["share_of_pool"], 0.4, places=2)

    def test_a_minimum_ticket_attack_is_profitable_which_is_the_point(self):
        from f02.indexer.ticket import attack_roi
        roi = attack_roi(100_000, 1_000, 100.0)
        self.assertGreater(roi["profit_usd_per_day"], 10)
        self.assertLess(roi["share_of_pool"], 0.4)

    def test_the_gate_bounds_p_open_by_honest_demand(self):
        from f02.indexer.ticket import gate_max_p_open
        self.assertAlmostEqual(gate_max_p_open(1_000, 100_000), 0.0166666, places=5)
        self.assertAlmostEqual(gate_max_p_open(600, 100_000), 0.01, places=6)

    def test_the_bond_is_proportional_to_the_weight_it_buys(self):
        from f02.indexer.ticket import bond_for_weight
        self.assertAlmostEqual(bond_for_weight(100_000, 0.4), 36_000.0, places=-1)
        self.assertAlmostEqual(bond_for_weight(100_000, 0.2) * 2,
                               bond_for_weight(100_000, 0.4), places=-1)
