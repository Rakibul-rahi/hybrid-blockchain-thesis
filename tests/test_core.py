"""
Unit tests that need no running process:

    python -m unittest discover -s tests -v

The attacks against live processes are in evaluation/part_c.py.
"""

import itertools
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from authority import checks                                      # noqa: E402
from blockchain import merkle                                     # noqa: E402
from blockchain.blockchain import compute_block_hash, verify_header_chain   # noqa: E402
from core import record as rec                                    # noqa: E402
from core.util import b64d, b64e                                  # noqa: E402
from lajts import model                                           # noqa: E402
from lajts.selector import (AuthorityInfo, Limits, Profile, StorageInfo, select)   # noqa: E402
from security import credentials, encryption, reply_box, signing, tdh2            # noqa: E402
from storage import reed_solomon as rs                            # noqa: E402
from storage.cid import compute_cid                               # noqa: E402


class TDH2Tests(unittest.TestCase):
    def test_any_t_of_m_recover_the_key(self):
        for t, m in ((2, 3), (3, 5), (4, 7)):
            pk, shares = tdh2.deal(t, m)
            key = os.urandom(32)
            ct = tdh2.encrypt(pk, key, b"L")
            parts = {i: tdh2.share_decrypt(pk, ct, b"L", i, s) for i, s in shares.items()}
            for subset in itertools.combinations(parts, t):
                self.assertEqual(tdh2.combine(pk, ct, b"L", {i: parts[i] for i in subset}), key)

    def test_fewer_than_t_shares_are_refused(self):
        pk, shares = tdh2.deal(3, 5)
        ct = tdh2.encrypt(pk, os.urandom(32), b"L")
        parts = {i: tdh2.share_decrypt(pk, ct, b"L", i, shares[i]) for i in (1, 2)}
        with self.assertRaises(tdh2.TDH2Error):
            tdh2.combine(pk, ct, b"L", parts)

    def test_label_binding_and_malleability(self):
        pk, shares = tdh2.deal(2, 3)
        ct = tdh2.encrypt(pk, os.urandom(32), b"file-A")
        self.assertTrue(tdh2.verify_ciphertext(pk, ct, b"file-A"))
        self.assertFalse(tdh2.verify_ciphertext(pk, ct, b"file-B"))
        with self.assertRaises(tdh2.TDH2Error):
            tdh2.share_decrypt(pk, ct, b"file-B", 1, shares[1])
        for pos in (0, 40, 70, 110, 150):
            bad = bytearray(ct)
            bad[pos] ^= 1
            self.assertFalse(tdh2.verify_ciphertext(pk, bytes(bad), b"file-A"))

    def test_dleq_rejects_a_wrong_share(self):
        pk, shares = tdh2.deal(2, 3)
        ct = tdh2.encrypt(pk, os.urandom(32), b"L")
        good = tdh2.share_decrypt(pk, ct, b"L", 1, shares[1])
        self.assertTrue(tdh2.verify_share(pk, ct, 1, good))
        self.assertFalse(tdh2.verify_share(pk, ct, 2, good))
        forged = tdh2.share_decrypt(pk, ct, b"L", 1, shares[2])      # wrong key share
        self.assertFalse(tdh2.verify_share(pk, ct, 1, forged))


class StorageTests(unittest.TestCase):
    def test_reed_solomon_any_k_of_n(self):
        data = os.urandom(10_007)
        for k, n in ((1, 3), (2, 3), (4, 8), (6, 8)):
            shards = rs.encode(data, k, n)
            self.assertEqual(b"".join(shards[:k])[:len(data)], data)       # systematic
            for subset in itertools.combinations(range(n), k):
                self.assertEqual(rs.decode({i: shards[i] for i in subset}, k, n, len(data)), data)

    def test_cid_reference_vectors(self):
        self.assertEqual(compute_cid(b""), "QmbFMke1KXqnYyBBWxB74N4c5SBnJMVAiMNRcGu6x1AwQH")
        self.assertEqual(compute_cid(b"hello world\n"),
                         "QmT78zSuBmuS4z925WZfrqQ1qHaJ56DQaTfyMUF7F8ff5o")
        big = os.urandom(700_000)
        self.assertNotEqual(compute_cid(big), compute_cid(big[:-1] + b"\x00"))

    def test_aes_gcm_detects_tampering(self):
        key, nonce = encryption.new_key(), encryption.new_nonce()
        c = bytearray(encryption.encrypt(key, nonce, b"secret", b"id"))
        c[0] ^= 1
        with self.assertRaises(encryption.DecryptionError):
            encryption.decrypt(key, nonce, bytes(c), b"id")


class ChainTests(unittest.TestCase):
    def test_merkle_proofs(self):
        for count in (1, 2, 3, 5, 8, 13):
            hashes = [os.urandom(32).hex() for _ in range(count)]
            root = merkle.merkle_root(hashes)
            for i, h in enumerate(hashes):
                proof = merkle.merkle_proof(hashes, i)
                self.assertTrue(merkle.verify_proof(h, proof, root))
                self.assertFalse(merkle.verify_proof(os.urandom(32).hex(), proof, root))

    def test_block_hash_covers_batch_cid_and_root(self):
        base = compute_block_hash("00" * 32, "QmBatch", "11" * 32, 1000, "Node_A")
        self.assertNotEqual(base, compute_block_hash("00" * 32, "QmOther", "11" * 32, 1000, "Node_A"))
        self.assertNotEqual(base, compute_block_hash("00" * 32, "QmBatch", "22" * 32, 1000, "Node_A"))
        block = {"Index": 1, "Timestamp": 1000, "Previous Hash": "00" * 32, "Batch CID": "QmBatch",
                 "Merkle Root": "11" * 32, "Validator": "Node_A", "Block Hash": base}
        self.assertTrue(verify_header_chain([block]))
        block["Merkle Root"] = "22" * 32
        self.assertFalse(verify_header_chain([block]))


class LajtsTests(unittest.TestCase):
    """The worked example of the thesis, with telemetry chosen to match its predicted times."""

    def setUp(self):
        bws = [2.0, 1.96, 1.8, 1.667, 1.41, 1.325, 1.1, 1.0]
        self.storage = [StorageInfo(f"e{i}", f"d{i}", 0.95, 0.05, b * 1e6)
                        for i, b in enumerate(bws)]
        times = [0.09, 0.105, 0.12, 0.125, 0.130, 0.150, 0.160]
        self.auth = [AuthorityInfo(f"a{i + 1}", 0.98, t) for i, t in enumerate(times)]
        self.profiles = [Profile("2of3", 2, 3, ["a1", "a2", "a3"]),
                         Profile("3of5", 3, 5, [f"a{i}" for i in range(1, 6)]),
                         Profile("4of7", 4, 7, [f"a{i}" for i in range(1, 8)])]
        self.limits = Limits(0.994, 0.01, 2.0, 0.05)

    def pick(self, strategy):
        return select(strategy, self.storage, self.auth, self.profiles, 6_000_000, self.limits)

    def test_formulas(self):
        self.assertAlmostEqual(model.binomial_tail(6, 8, 0.95), 0.9942, places=4)
        self.assertAlmostEqual(model.binomial_tail(3, 5, 0.98), 0.99992, places=5)
        self.assertAlmostEqual(model.compromise_risk(2, 3, 0.05), 0.00725, places=5)
        self.assertAlmostEqual(model.compromise_risk(3, 5, 0.05), 0.00116, places=5)

    def test_joint_choice_beats_independent(self):
        s1, s2, s3, s5 = self.pick("S1"), self.pick("S2"), self.pick("S3"), self.pick("S5")
        first = self.pick("authority_first")
        self.assertEqual((s1.key(), s1.feasible), ("(2,3)+(2,3)", False))      # fails availability
        self.assertEqual((s2.key(), s2.feasible), ("(4,8)+(4,7)", True))
        self.assertEqual(s3.key(), "(5,8)+(2,3)")
        self.assertEqual(first.key(), "(5,7)+(2,3)")
        self.assertEqual(s5.key(), "(6,8)+(3,5)")
        self.assertAlmostEqual(s5.a_joint, 0.9941, places=4)
        self.assertLess(s5.predicted_s, s3.predicted_s)                         # faster
        self.assertLess(s5.overhead, s3.overhead)                               # cheaper
        self.assertLess(s5.r_c, s3.r_c)                                         # safer
        self.assertAlmostEqual(s5.t_shards_s, 0.805, places=2)

    def test_a_down_endpoint_is_not_chosen(self):
        self.storage[0].up = False
        self.assertNotIn("e0", self.pick("S5").endpoints)


class AuthorityCheckTests(unittest.TestCase):
    """The five checks, in process."""

    @classmethod
    def setUpClass(cls):
        cls.pk, cls.shares = tdh2.deal(2, 3)
        cls.issuer = credentials.issuer_keygen(credentials.DEFAULT_SCHEME)
        cls.owner = signing.generate_private_key()
        cls.reader = signing.generate_private_key()
        cls.policy = credentials.make_policy(cls.issuer["scheme"], cls.issuer["pk"],
                                             {"role": "member"})
        cls.policy_id = credentials.policy_id(cls.policy)
        cls.cred = credentials.issue(cls.issuer, {"role": "member", "name": "Bob"},
                                     signing.public_hex(cls.reader))
        cls.key = os.urandom(32)

    def record(self, owner=None, policy_id=None, ek=None):
        owner = owner or self.owner
        policy_id = policy_id or self.policy_id
        file_id = os.urandom(16).hex()
        owner_pk = signing.public_hex(owner)
        if ek is None:
            ek = b64e(tdh2.encrypt(self.pk, self.key,
                                   rec.compute_label(file_id, policy_id, owner_pk)))
        r = rec.build_record(file_id=file_id, owner_pk=owner_pk, k=1, n=2,
                             shards=[{"e": "x", "cid": "Qa"}, {"e": "y", "cid": "Qb"}],
                             t=2, m=3, profile="2of3", ek=ek, nonce=b64e(os.urandom(12)),
                             policy_id=policy_id, size=100)
        return rec.sign_record(r, owner)

    def request(self, record, policy=None, ts=None):
        policy = policy or self.policy
        esk, epk = reply_box.new_one_time_key()
        nonce = rec.make_nonce(rec.record_hash(record), b64e(epk), b64e(os.urandom(16)), ts=ts)
        proof = credentials.derive_proof(self.cred, self.policy, rec.nonce_bytes(nonce),
                                         holder_sk=self.reader)
        return {"record": record, "policy": policy, "proof": proof, "nonce": nonce}, esk

    def ask(self, request, index=1):
        return checks.process(request, authority_id=f"a{index}", index=index,
                              shares={"2of3": self.shares[index]},
                              profile_pks={"2of3": self.pk}, freshness_s=60)

    def rejected_at(self, request):
        with self.assertRaises(checks.Rejected) as ctx:
            self.ask(request)
        return ctx.exception.check

    def test_honest_request_recovers_the_key(self):
        record = self.record()
        request, esk = self.request(record)
        parts = {}
        for i in (1, 3):
            reply = self.ask(request, i)
            body = reply_box.open_box(esk, b64d(reply["box"]),
                                      checks.reply_aad(f"a{i}", request["nonce"]))
            import json
            parts[i] = b64d(json.loads(body)["share"])
        self.assertEqual(tdh2.combine(self.pk, b64d(record["ek"]), rec.record_label(record), parts),
                         self.key)

    def test_check1_forged_record(self):
        record = self.record()
        record["size"] = 999
        self.assertEqual(self.rejected_at(self.request(record)[0]), 1)

    def test_check2_copied_encrypted_key(self):
        victim = self.record()
        mallory = signing.generate_private_key()
        forged = self.record(owner=mallory, ek=victim["ek"])         # Hole 1
        self.assertEqual(self.rejected_at(self.request(forged)[0]), 2)

    def test_check3_swapped_policy(self):
        easy = credentials.make_policy(self.issuer["scheme"], self.issuer["pk"], {})
        self.assertEqual(self.rejected_at(self.request(self.record(), policy=easy)[0]), 3)

    def test_check4_stale_or_misdirected_nonce(self):
        record = self.record()
        old = rec.now_ms() - 3_600_000 if hasattr(rec, "now_ms") else 0
        self.assertEqual(self.rejected_at(self.request(record, ts=old or 1)[0]), 4)
        request, _ = self.request(self.record())
        request["record"] = record                                   # proof made for another file
        self.assertEqual(self.rejected_at(request), 4)

    def test_check5_proof_moved_to_another_one_time_key(self):
        request, _ = self.request(self.record())
        _sk, attacker_epk = reply_box.new_one_time_key()
        request["nonce"]["epk"] = b64e(attacker_epk)                 # Hole 2
        self.assertEqual(self.rejected_at(request), 5)

    def test_replayed_reply_is_useless_to_others(self):
        request, _esk = self.request(self.record())
        reply = self.ask(request)
        other_sk, _ = reply_box.new_one_time_key()
        with self.assertRaises(reply_box.ReplyBoxError):
            reply_box.open_box(other_sk, b64d(reply["box"]),
                               checks.reply_aad("a1", request["nonce"]))


if __name__ == "__main__":
    unittest.main()
