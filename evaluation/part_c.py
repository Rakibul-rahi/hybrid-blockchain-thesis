# ============================================================
# evaluation/part_c.py — do the security fixes hold?
#
#   python -m evaluation.part_c
#
# Each test is an attack that must FAIL, run against live processes
# (8 emulated storage endpoints, 7 authorities, the node).
#
#   1  copy E(K) into a record with another policy / owner
#        -> every authority rejects it at the label check
#   2  alter one byte of E(K)            -> validity proof fails
#   3  replay a captured request         -> replies arrive but cannot
#                                           be opened without the
#                                           one-time private key
#   4  request with an old timestamp     -> rejected as stale
#   5  one authority returns a wrong partial decryption
#        -> its DLEQ proof fails; K is still recovered
#   6  corrupt one stored shard          -> CID mismatch; replaced
#   7  alter a record inside a batch     -> Merkle proof fails
# ============================================================

from evaluation import common  # must be first: selects the isolated deployment

import copy
import json
import os
import sys

import requests

from blockchain import merkle
from client.pipeline import Client, ClientError
from config import Config
from core import record as rec
from core.util import b64d, b64e
from security import credentials, reply_box, tdh2


def ask_all(client: Client, request: dict, profile: str) -> list:
    """Send one access request to every authority of a profile; return (id, status, body)."""
    out = []
    for aid, _index, url in client.directory.profile_members(profile):
        r = requests.post(f"{url}/decrypt", json=request, timeout=20)
        out.append((aid, r.status_code, r.json()))
    return out


def all_rejected_at(replies, check: int) -> bool:
    return bool(replies) and all(status == 403 and body.get("check") == check
                                 for _a, status, body in replies)


def run() -> list:
    results = []

    def report(number, name, expected, passed, detail):
        results.append({"test": number, "attack": name, "expected": expected,
                        "result": "PASS" if passed else "FAIL", "detail": detail})
        print(f"  [{'PASS' if passed else 'FAIL'}] {number}. {name}\n         {detail}")

    tb = common.start_testbed(bw_scale=10)
    try:
        alice, bob, policy_id = common.make_parties()
        policy = alice.policies()[policy_id]
        alice.refresh_telemetry(rounds=2)
        bob.refresh_telemetry(rounds=2)

        secret = os.urandom(200_000)
        up = alice.upload(secret, "alice-secret.bin", policy_id)
        file_id = up["file_id"]
        common.wait_anchored(bob, [file_id])
        entry = requests.get(f"{bob.node_url}/api/records/{file_id}", timeout=10).json()
        alice_record = entry["record"]
        profile = alice_record["profile"]
        pk = bob.directory.profile_pk(profile)
        print(f"Target file {file_id[:12]}..., config ({up['k']},{up['n']})+({up['t']},{up['m']})\n")

        # Mallory: a registered user with her own key and her own easy policy.
        code = common.tb_setup.read_secret(Config.TESTBED_DIR, "enrol_code.txt")
        mallory = Client(os.path.join(Config.CLIENT_DATA_DIR, "mallory"))
        m_policy_id = mallory.create_policy({"role": "outsider"}, "a policy Mallory satisfies")
        m_policy = mallory.policies()[m_policy_id]
        mallory.request_credential({"role": "outsider"}, code)
        m_cred = mallory.find_credential(m_policy)

        # ── 1: copy E(K) into another record ────────────────
        forged = rec.build_record(
            file_id=os.urandom(16).hex(), owner_pk=mallory.owner_pk,
            k=alice_record["k"], n=alice_record["n"], shards=alice_record["shards"],
            t=alice_record["t"], m=alice_record["m"], profile=profile,
            ek=alice_record["ek"],                       # <- Alice's encrypted key, copied
            nonce=alice_record["nonce"], policy_id=m_policy_id, size=alice_record["size"])
        forged = rec.sign_record(forged, mallory.owner_sk)
        request, _esk = mallory.build_access_request(forged, m_policy, m_cred)
        replies = ask_all(mallory, request, profile)
        node = requests.post(f"{mallory.node_url}/api/records",
                             json={"record": forged, "policy": m_policy}, timeout=10)
        ok = all_rejected_at(replies, 2) and node.status_code == 403
        report(1, "Copy E(K) into a record with a different policy and owner",
               "every authority rejects at the label check", ok,
               f"{sum(1 for _a, s, b in replies if s == 403 and b.get('check') == 2)}/"
               f"{len(replies)} authorities rejected at check 2 (label / validity proof); "
               f"node admission HTTP {node.status_code}")

        # ── 2: alter one byte of E(K) ───────────────────────
        ct = bytearray(b64d(alice_record["ek"]))
        ct[7] ^= 0x01
        altered = dict(rec.unsigned_view(alice_record), ek=b64e(bytes(ct)))
        altered = rec.sign_record(altered, alice.owner_sk)      # even re-signed by the owner
        request, _esk = alice.build_access_request(altered, policy, alice.find_credential(policy))
        replies = ask_all(alice, request, profile)
        local = tdh2.verify_ciphertext(pk, bytes(ct), rec.record_label(altered))
        ok = all_rejected_at(replies, 2) and not local
        report(2, "Alter one byte of E(K)", "validity proof fails", ok,
               f"local validity check: {local}; "
               f"{sum(1 for _a, s, _b in replies if s == 403)}/{len(replies)} authorities rejected")

        # ── 3: replay a captured request ────────────────────
        cred = bob.find_credential(policy)
        captured, bob_esk = bob.build_access_request(alice_record, policy, cred)
        replies = ask_all(mallory, copy.deepcopy(captured), profile)     # replayed verbatim
        attacker_sk, attacker_epk = reply_box.new_one_time_key()
        opened = 0
        for aid, _status, body in replies:
            try:
                reply_box.open_box(attacker_sk, b64d(body["box"]),
                                   common_reply_aad(aid, captured["nonce"]))
                opened += 1
            except (reply_box.ReplyBoxError, KeyError):
                pass
        owner_opened = sum(1 for aid, _s, body in replies if _can_open(bob_esk, aid, body, captured))
        swapped = copy.deepcopy(captured)
        swapped["nonce"]["epk"] = b64e(attacker_epk)             # try to redirect the replies
        swap_replies = ask_all(mallory, swapped, profile)
        ok = (all(s == 200 for _a, s, _b in replies) and opened == 0
              and owner_opened == len(replies) and all_rejected_at(swap_replies, 5))
        report(3, "Replay a captured request from another machine",
               "replies arrive but cannot be decrypted without the one-time private key", ok,
               f"{len(replies)} replies arrived; attacker opened {opened}; the real reader "
               f"could open {owner_opened}; swapping in the attacker's one-time key -> "
               f"{sum(1 for _a, s, b in swap_replies if b.get('check') == 5)}/"
               f"{len(swap_replies)} rejected at check 5 (proof bound to the nonce)")

        # ── 4: old timestamp ────────────────────────────────
        old_sk, old_epk = reply_box.new_one_time_key()
        old_nonce = rec.make_nonce(rec.record_hash(alice_record), b64e(old_epk),
                                   b64e(os.urandom(16)),
                                   ts=common.time.time_ns() // 1_000_000
                                   - (Config.FRESHNESS_WINDOW_S + 600) * 1000)
        old_request = {"record": alice_record, "policy": policy, "nonce": old_nonce,
                       "proof": credentials.derive_proof(cred, policy, rec.nonce_bytes(old_nonce),
                                                         holder_sk=bob.owner_sk)}
        replies = ask_all(bob, old_request, profile)
        report(4, "Send a request with an old timestamp", "rejected as stale",
               all_rejected_at(replies, 4),
               f"{sum(1 for _a, s, b in replies if b.get('check') == 4)}/{len(replies)} "
               f"rejected at check 4 (freshness)")

        # ── 5: one authority returns a wrong partial decryption ──
        common.set_fault(tb, "a1", byzantine=True)
        try:
            _name, data, stats = bob.retrieve(file_id)
            bad = [r for r in stats["authority"]["rejected"] if "DLEQ" in r]
            direct, esk5 = bob.build_access_request(alice_record, policy, cred)
            a1 = [x for x in bob.directory.profile_members(profile) if x[0] == "a1"][0]
            reply = requests.post(f"{a1[2]}/decrypt", json=direct, timeout=20).json()
            try:
                bob.open_reply(reply, esk5, direct["nonce"], pk, b64d(alice_record["ek"]),
                               "a1", a1[1])
                dleq_caught = False
            except ClientError as exc:
                dleq_caught = "DLEQ" in str(exc)
            ok = data == secret and dleq_caught
            detail = (f"a1's reply failed its DLEQ check: {dleq_caught}; file still recovered "
                      f"from authorities {stats['authority']['replies_used']}"
                      f"{' (a1 discarded in this read)' if bad else ''}")
        except ClientError as exc:
            ok, detail = False, f"read failed: {exc}"
        finally:
            common.set_fault(tb, "a1", byzantine=False)
        report(5, "One authority returns a wrong partial decryption",
               "its DLEQ proof fails; K is still recovered from the others", ok, detail)

        # ── 6: corrupt one stored shard ─────────────────────
        victim = alice_record["shards"][0]["e"]
        common.set_fault(tb, victim, corrupt=True)
        try:
            _name, data, stats = bob.retrieve(file_id)
            mismatch = [f for f in stats["storage"]["failures"] if "CID mismatch" in f]
            ok = data == secret and bool(mismatch)
            detail = (f"shard on {victim} failed its CID check ({len(mismatch)} discarded); "
                      f"replaced, shards used {stats['storage']['shards_used']}, "
                      f"file recovered intact: {data == secret}")
        except ClientError as exc:
            ok, detail = False, f"read failed: {exc}"
        finally:
            common.set_fault(tb, victim, corrupt=False)
        report(6, "Corrupt one stored shard", "CID mismatch; a hedge request replaces it",
               ok, detail)

        # ── 7: alter a record inside a batch ────────────────
        header = bob.headers()[entry["block_index"]]
        genuine = merkle.verify_proof(entry["record_hash"], entry["merkle_proof"],
                                      header["Merkle Root"])
        tampered = copy.deepcopy(alice_record)
        tampered["shards"][0]["cid"] = "Qm" + "1" * 44
        forged_ok = merkle.verify_proof(rec.record_hash(tampered), entry["merkle_proof"],
                                        header["Merkle Root"])
        batch = requests.get(f"{bob.node_url}/api/batches/{entry['block_index']}",
                             timeout=10).json()
        batch["records"][entry["leaf_index"]] = tampered
        new_root = merkle.merkle_root([rec.record_hash(r) for r in batch["records"]])
        ok = genuine and not forged_ok and new_root != header["Merkle Root"]
        report(7, "Alter a record inside a batch",
               "Merkle proof fails against the anchored root", ok,
               f"genuine record proves: {genuine}; altered record proves: {forged_ok}; "
               f"altered batch root matches the chain: {new_root == header['Merkle Root']}")
    finally:
        common.reset_faults(tb)
        tb.stop()
    return results


def common_reply_aad(authority_id, nonce):
    from authority.checks import reply_aad
    return reply_aad(authority_id, nonce)


def _can_open(esk, authority_id, body, request) -> bool:
    try:
        reply_box.open_box(esk, b64d(body["box"]), common_reply_aad(authority_id, request["nonce"]))
        return True
    except (reply_box.ReplyBoxError, KeyError):
        return False


def main():
    print("Part C — each attack must fail\n")
    results = run()
    path = common.write_csv("part_c_security.csv", results)
    with open(os.path.join(common.RESULTS_DIR, "part_c_security.json"), "w",
              encoding="utf-8") as fh:
        json.dump(results, fh, indent=1)
    passed = sum(1 for r in results if r["result"] == "PASS")
    print(f"\n{passed}/{len(results)} attacks failed as required. Results: {path}")
    sys.exit(0 if passed == len(results) == 7 else 1)


if __name__ == "__main__":
    main()
