import json
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from campaign import protocol as P
from campaign import tool

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)
RECORD_13_INPUT = "4b43057c630442cee0f28d8cb828f2ac"
RECORD_13_DIGEST = "4b43057c630443e287ab2bbb72af534a"


class CampaignGeometryTests(unittest.TestCase):
    def test_default_geometry(self):
        self.assertEqual(P.DEFAULT_SHARD_BITS, 40)
        self.assertEqual(P.SHARD_SIZE, 1 << 40)
        self.assertEqual(P.SHARD_COUNT, 1 << 88)
        self.assertEqual(P.shard_count(40), 1 << 88)
        self.assertEqual(P.shard_hex_width(40), 22)
        self.assertEqual(P.shard_to_hex(0), "0" * 22)
        self.assertEqual(P.shard_to_hex(P.SHARD_COUNT - 1), "f" * 22)

    def test_shard_range_and_domain_end(self):
        start, end = P.shard_range(0)
        self.assertEqual(start, 0)
        self.assertEqual(end, 1 << 40)
        last = P.SHARD_COUNT - 1
        start, end = P.shard_range(last)
        self.assertEqual(start, ((1 << 128) - 1) >> 40 << 40)
        self.assertEqual(end, P.DOMAIN_SIZE)
        self.assertEqual(P.format_bound(end), "1" + "0" * 32)
        self.assertEqual(P.parse_index("1" + "0" * 32, allow_domain_end=True), P.DOMAIN_SIZE)
        self.assertEqual(P.shard_id_for_index(1 << 40), 1)
        self.assertEqual(P.shard_id_for_index((1 << 40) - 1), 0)

    def test_small_shard_bits_geometry(self):
        self.assertEqual(P.shard_count(10), 1 << 118)
        self.assertEqual(P.shard_range(0, 10), (0, 1024))
        self.assertEqual(P.shard_range(1, 10), (1024, 2048))
        self.assertEqual(len(P.shard_to_hex(0, 10)), P.shard_hex_width(10))

    def test_paths(self):
        path = P.state_path("/tmp/state", 0)
        self.assertEqual(path, Path("/tmp/state/state/shards/00/00000000000000000000.json"))
        rpath = P.result_path("/tmp/state", "prefix_match", RECORD_13_INPUT)
        self.assertEqual(
            rpath,
            Path("/tmp/state/results/prefix_match") / (RECORD_13_INPUT + ".json"),
        )


class CampaignStateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.bits = 10

    def test_claim_lowest_contention_and_resume(self):
        first = P.claim_shard(
            self.root, "node-a", shard_bits=self.bits, lease_seconds=3600, now=NOW
        )
        self.assertEqual(P.parse_shard_text(first["shard"], self.bits), 0)
        self.assertEqual(first["status"], "claimed")
        self.assertIn("lease_until", first)

        second = P.claim_shard(
            self.root, "node-b", shard_bits=self.bits, lease_seconds=3600, now=NOW
        )
        self.assertEqual(P.parse_shard_text(second["shard"], self.bits), 1)

        with self.assertRaises(P.ClaimError):
            P.claim_shard(
                self.root,
                "node-b",
                shard=0,
                shard_bits=self.bits,
                lease_seconds=3600,
                now=NOW,
            )

        resumed = P.claim_shard(
            self.root,
            "node-a",
            shard_bits=self.bits,
            lease_seconds=3600,
            now=NOW,
            resume_own=True,
        )
        self.assertEqual(resumed["shard"], first["shard"])

        with self.assertRaises(P.ValidationError):
            P.claim_shard(
                self.root,
                "node-c",
                policy="unknown",
                shard_bits=self.bits,
                lease_seconds=3600,
                now=NOW,
            )

    def test_heartbeat_lease_expiry_takeover_and_finish(self):
        claim = P.claim_shard(
            self.root, "node-a", shard=0, shard_bits=self.bits, lease_seconds=3600, now=NOW
        )
        self.assertEqual(claim["next_index"], "0" * 32)

        best = P.make_best(13, RECORD_13_INPUT, RECORD_13_DIGEST)
        hb = P.heartbeat_shard(
            self.root,
            0,
            "node-a",
            100,
            shard_bits=self.bits,
            lease_seconds=3600,
            now=NOW + timedelta(minutes=10),
            best=best,
            backend="python",
        )
        self.assertEqual(P.parse_index(hb["next_index"]), 100)
        self.assertEqual(hb["best"]["score"], 13)

        with self.assertRaises(P.ValidationError):
            P.heartbeat_shard(
                self.root,
                0,
                "node-a",
                99,
                shard_bits=self.bits,
                lease_seconds=3600,
                now=NOW + timedelta(minutes=11),
            )

        with self.assertRaises(P.LeaseLost):
            P.heartbeat_shard(
                self.root,
                0,
                "node-b",
                100,
                shard_bits=self.bits,
                lease_seconds=3600,
                now=NOW + timedelta(minutes=11),
            )

        expired = NOW + timedelta(minutes=10, seconds=3601)
        takeover = P.claim_shard(
            self.root,
            "node-b",
            shard=0,
            shard_bits=self.bits,
            lease_seconds=3600,
            now=expired,
        )
        self.assertEqual(takeover["owner"], "node-b")
        self.assertEqual(P.parse_index(takeover["next_index"]), 100)
        self.assertEqual(takeover["best"]["score"], 13)

        with self.assertRaises(P.LeaseLost):
            P.heartbeat_shard(
                self.root,
                0,
                "node-a",
                101,
                shard_bits=self.bits,
                lease_seconds=3600,
                now=expired,
            )

        finished = P.finish_shard(
            self.root,
            0,
            "node-b",
            shard_bits=self.bits,
            now=expired + timedelta(seconds=1),
            backend="opencl",
        )
        self.assertEqual(finished["status"], "done")
        self.assertEqual(P.parse_index(finished["next_index"]), 1024)
        self.assertEqual(finished["best"]["score"], 13)
        self.assertNotIn("lease_until", finished)

        with self.assertRaises(P.ClaimError):
            P.claim_shard(
                self.root,
                "node-c",
                shard=0,
                shard_bits=self.bits,
                lease_seconds=3600,
                now=expired + timedelta(days=1),
            )

        errors = P.validate_state_root_errors(self.root, shard_bits=self.bits)
        self.assertEqual(errors, [])

    def test_release_and_reclaim_preserves_progress(self):
        P.claim_shard(self.root, "node-a", shard=0, shard_bits=self.bits, lease_seconds=3600, now=NOW)
        P.heartbeat_shard(
            self.root, 0, "node-a", 512, shard_bits=self.bits, lease_seconds=3600,
            now=NOW + timedelta(minutes=1),
        )
        with self.assertRaises(P.ValidationError):
            P.release_shard(
                self.root, 0, "node-a", shard_bits=self.bits,
                now=NOW + timedelta(minutes=2), next_index=511,
            )
        released = P.release_shard(
            self.root, 0, "node-a", shard_bits=self.bits,
            now=NOW + timedelta(minutes=2), next_index=512,
        )
        self.assertEqual(released["status"], "released")
        self.assertEqual(P.parse_index(released["next_index"]), 512)

        reclaimed = P.claim_shard(
            self.root, "node-b", shard=0, shard_bits=self.bits,
            lease_seconds=3600, now=NOW + timedelta(minutes=3),
        )
        self.assertEqual(reclaimed["owner"], "node-b")
        self.assertEqual(P.parse_index(reclaimed["next_index"]), 512)

    def test_status_report(self):
        P.claim_shard(self.root, "node-a", shard=0, shard_bits=self.bits, lease_seconds=3600, now=NOW)
        P.finish_shard(
            self.root, 0, "node-a", shard_bits=self.bits, now=NOW + timedelta(seconds=1)
        )
        P.claim_shard(self.root, "node-b", shard=1, shard_bits=self.bits, lease_seconds=3600, now=NOW)
        P.release_shard(
            self.root, 1, "node-b", shard_bits=self.bits, now=NOW + timedelta(seconds=2),
            next_index=1024,
        )
        report = P.status_report(self.root, shard_bits=self.bits, now=NOW + timedelta(seconds=3))
        self.assertEqual(report["counts"]["done"], 1)
        self.assertEqual(report["counts"]["released"], 1)
        self.assertEqual(report["done_shards"], [P.shard_to_hex(0, self.bits)])
        self.assertEqual(report["coverage"][0]["shards"], 1)
        self.assertEqual(report["next_candidate"]["shard"], P.shard_to_hex(1, self.bits))
        self.assertEqual(report["errors"], [])


class CampaignResultTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_prefix_match_verifier_and_write(self):
        score = P.common_prefix(RECORD_13_INPUT, RECORD_13_DIGEST)
        self.assertEqual(score, 13)
        record = P.make_result_record(
            "prefix_match",
            input_hex=RECORD_13_INPUT,
            digest=RECORD_13_DIGEST,
            owner="node-a",
            target_k=13,
            score=score,
        )
        path, created = P.write_result(self.root, record)
        self.assertTrue(created)
        self.assertEqual(path, P.result_path(self.root, "prefix_match", RECORD_13_INPUT))
        _, created_again = P.write_result(self.root, record)
        self.assertFalse(created_again)
        self.assertEqual(P.validate_state_root_errors(self.root), [])

        tampered = dict(record)
        tampered["score"] = 12
        with self.assertRaises(P.ValidationError):
            P.validate_result_record(tampered)
        tampered = dict(record)
        tampered["digest"] = "0" * 32
        with self.assertRaises(P.ValidationError):
            P.validate_result_record(tampered)
        tampered = dict(record)
        tampered["target_k"] = 14
        with self.assertRaises(P.ValidationError):
            P.validate_result_record(tampered)

    def test_unknown_result_type_rejected(self):
        record = {
            "schema": 1,
            "kind": "campaign_result",
            "type": "unknown_property",
            "input": "0" * 32,
            "digest": P.md5_hex("0" * 32),
            "owner": "node-a",
            "timestamp": P.format_time(NOW),
        }
        with self.assertRaises(P.UnsupportedResultType):
            P.validate_result_record(record)

    def test_fixed_point_and_reverse_verifiers(self):
        input_hex = "0123456789abcdef0123456789abcdef"
        timestamp = P.format_time(NOW)

        fixed = {
            "schema": 1,
            "kind": "campaign_result",
            "type": "fixed_point",
            "input": input_hex,
            "digest": input_hex,
            "owner": "node-a",
            "timestamp": timestamp,
        }
        with self.assertRaises(P.ValidationError):
            P.validate_result_record(fixed)
        with mock.patch.object(P, "md5_hex", return_value=input_hex):
            P.validate_result_record(fixed)

        reverse_input = "0123456789abcdef0123456789abcdef"
        reverse_digest = reverse_input[::-1]
        reverse = {
            "schema": 1,
            "kind": "campaign_result",
            "type": "digest_equals_reverse",
            "input": reverse_input,
            "digest": reverse_digest,
            "owner": "node-a",
            "timestamp": timestamp,
        }
        with self.assertRaises(P.ValidationError):
            P.validate_result_record(reverse)
        with mock.patch.object(P, "md5_hex", return_value=reverse_digest):
            P.validate_result_record(reverse)


class CampaignProposalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name) / "base"
        self.head = Path(self.tmp.name) / "head"
        self.base.mkdir()
        self.bits = 10

    def _clone_head(self):
        if self.head.exists():
            shutil.rmtree(self.head)
        shutil.copytree(self.base, self.head)

    def test_new_claim_and_valid_proposal(self):
        self._clone_head()
        P.claim_shard(
            self.head, "node-a", shard=0, shard_bits=self.bits,
            lease_seconds=3600, now=NOW,
        )
        errors = P.validate_proposal(self.base, self.head, now=NOW)
        self.assertEqual(errors, [])

    def test_active_lease_conflict_rejected(self):
        P.claim_shard(
            self.base, "node-a", shard=0, shard_bits=self.bits,
            lease_seconds=3600, now=NOW,
        )
        self._clone_head()
        record = P.load_state(self.head, 0, self.bits)
        record["owner"] = "node-b"
        record["updated_at"] = P.format_time(NOW + timedelta(minutes=1))
        record["lease_until"] = P.format_time(NOW + timedelta(seconds=3600))
        P.atomic_write_json(P.state_path(self.head, 0, self.bits), record)
        errors = P.validate_proposal(self.base, self.head, now=NOW + timedelta(minutes=1))
        self.assertTrue(any("租约未过期" in err for err in errors), errors)

    def test_expired_takeover_accepted_and_regression_rejected(self):
        P.claim_shard(
            self.base, "node-a", shard=0, shard_bits=self.bits,
            lease_seconds=3600, now=NOW,
        )
        P.heartbeat_shard(
            self.base, 0, "node-a", 200, shard_bits=self.bits,
            lease_seconds=3600, now=NOW,
        )
        self._clone_head()
        later = NOW + timedelta(seconds=3601)
        takeover = P.claim_shard(
            self.head, "node-b", shard=0, shard_bits=self.bits,
            lease_seconds=3600, now=later,
        )
        self.assertEqual(P.parse_index(takeover["next_index"]), 200)
        self.assertEqual(P.validate_proposal(self.base, self.head, now=later), [])

        # next_index 回退被拒绝。
        bad = P.load_state(self.head, 0, self.bits)
        bad["next_index"] = P.format_index(100)
        P.atomic_write_json(P.state_path(self.head, 0, self.bits), bad)
        errors = P.validate_proposal(self.base, self.head, now=later)
        self.assertTrue(any("next_index 回退" in err for err in errors), errors)

    def test_done_immutable_and_results_append_only(self):
        P.claim_shard(
            self.base, "node-a", shard=0, shard_bits=self.bits,
            lease_seconds=3600, now=NOW,
        )
        P.finish_shard(
            self.base, 0, "node-a", shard_bits=self.bits,
            now=NOW + timedelta(seconds=1),
        )
        record = P.make_result_record(
            "prefix_match",
            input_hex=RECORD_13_INPUT,
            digest=RECORD_13_DIGEST,
            owner="node-a",
            target_k=13,
            score=13,
            timestamp=NOW,
        )
        P.write_result(self.base, record)

        self._clone_head()
        # 新增合法结果应当通过。
        new_input = None
        for i in range(100):
            candidate = P.format_index(i)
            digest = P.md5_hex(candidate)
            if P.common_prefix(candidate, digest) >= 1:
                new_input = candidate
                new_digest = digest
                break
        self.assertIsNotNone(new_input)
        new_record = P.make_result_record(
            "prefix_match",
            input_hex=new_input,
            digest=new_digest,
            owner="node-a",
            target_k=1,
            score=P.common_prefix(new_input, new_digest),
            timestamp=NOW,
        )
        P.write_result(self.head, new_record)
        self.assertEqual(P.validate_proposal(self.base, self.head, now=NOW), [])

        # 修改已合并结果被拒绝。
        result_file = P.result_path(self.head, "prefix_match", RECORD_13_INPUT)
        changed = json.loads(result_file.read_text(encoding="utf-8"))
        changed["score"] = 12
        result_file.write_text(json.dumps(changed), encoding="utf-8")
        errors = P.validate_proposal(self.base, self.head, now=NOW)
        self.assertTrue(any("结果" in err for err in errors), errors)

        # 删除结果被拒绝。
        self._clone_head()
        P.result_path(self.head, "prefix_match", RECORD_13_INPUT).unlink()
        errors = P.validate_proposal(self.base, self.head, now=NOW)
        self.assertTrue(any("不允许删除结果文件" in err for err in errors), errors)

        # 修改 done 状态被拒绝。
        self._clone_head()
        state_file = P.state_path(self.head, 0, self.bits)
        done = P.load_state(self.head, 0, self.bits)
        done["owner"] = "node-b"
        P.atomic_write_json(state_file, done)
        errors = P.validate_proposal(self.base, self.head, now=NOW)
        self.assertTrue(any("done 状态不可修改" in err for err in errors), errors)

    def test_state_deletion_rejected(self):
        P.claim_shard(
            self.base, "node-a", shard=0, shard_bits=self.bits,
            lease_seconds=3600, now=NOW,
        )
        self._clone_head()
        P.state_path(self.head, 0, self.bits).unlink()
        errors = P.validate_proposal(self.base, self.head, now=NOW)
        self.assertTrue(any("不允许删除状态文件" in err for err in errors), errors)


class CampaignPrScopeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name) / "base"
        self.head = Path(self.tmp.name) / "head"
        self.base.mkdir()
        (self.base / "README.md").write_text("base\n", encoding="utf-8")
        (self.base / "campaign" / "state").mkdir(parents=True)
        (self.base / "campaign" / "results").mkdir(parents=True)
        (self.base / "campaign" / "tool.py").write_text("# trusted\n", encoding="utf-8")
        shutil.copytree(self.base, self.head)
        self.bits = 10

    def test_scope_allows_only_campaign_data_paths(self):
        P.claim_shard(
            self.head / "campaign", "node-a", shard=0, shard_bits=self.bits,
            lease_seconds=3600, now=NOW,
        )
        shutil.rmtree(self.head / "campaign" / "state" / ".locks", ignore_errors=True)
        self.assertEqual(P.validate_repo_paths(self.base, self.head), [])

        (self.head / "README.md").write_text("changed\n", encoding="utf-8")
        errors = P.validate_repo_paths(self.base, self.head)
        self.assertTrue(any("README.md" in err for err in errors), errors)

        shutil.copy2(self.base / "README.md", self.head / "README.md")
        (self.head / "campaign" / "tool.py").write_text("# changed\n", encoding="utf-8")
        errors = P.validate_repo_paths(self.base, self.head)
        self.assertTrue(any("campaign/tool.py" in err for err in errors), errors)

    def test_validate_cli_base_root_and_head_root(self):
        P.claim_shard(
            self.head / "campaign", "node-a", shard=0, shard_bits=self.bits,
            lease_seconds=3600, now=NOW,
        )
        shutil.rmtree(self.head / "campaign" / "state" / ".locks", ignore_errors=True)
        self.assertEqual(
            tool.main(["validate", "--base-root", str(self.base), "--head-root", str(self.head)]),
            0,
        )
        (self.head / "README.md").write_text("changed\n", encoding="utf-8")
        with mock.patch("sys.stderr"), mock.patch("sys.stdout"):
            code = tool.main(
                ["validate", "--base-root", str(self.base), "--head-root", str(self.head)]
            )
        self.assertEqual(code, 1)
        # 维护者 main -> campaign-state 代码同步 PR 可显式放行路径范围。
        with mock.patch("sys.stdout"):
            code = tool.main(
                [
                    "validate",
                    "--base-root",
                    str(self.base),
                    "--head-root",
                    str(self.head),
                    "--allow-code-sync",
                ]
            )
        self.assertEqual(code, 0)


class CampaignToolRunTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.state_dir = self.root / "campaign"
        self.runs_dir = self.root / "runs"
        self.bits = 10

    def _run(self, owner: str, shard: str = "0"):
        return tool.main(
            [
                "run",
                "--state-dir",
                str(self.state_dir),
                "--runs-dir",
                str(self.runs_dir),
                "--owner",
                owner,
                "--shard",
                shard,
                "--shard-bits",
                str(self.bits),
                "--target-k",
                "1",
                "--backend",
                "python",
                "--heartbeat-seconds",
                "3600",
                "--lease-seconds",
                "7200",
                "--poll-seconds",
                "0.02",
            ]
        )

    def test_run_completes_shard_and_writes_verified_results(self):
        code = self._run("node-a")
        self.assertEqual(code, 0)
        record = P.load_state(self.state_dir, 0, self.bits)
        self.assertEqual(record["status"], "done")
        self.assertEqual(P.parse_index(record["next_index"], allow_domain_end=True), 1024)
        self.assertEqual(record["owner"], "node-a")
        self.assertGreater(record["best"]["score"], 0)

        errors = P.validate_state_root_errors(self.state_dir, shard_bits=self.bits)
        self.assertEqual(errors, [])
        files = list(P.iter_result_files(self.state_dir))
        self.assertGreater(len(files), 0)
        for path in files:
            result = P.load_result_file(path)
            self.assertEqual(result["type"], "prefix_match")
            self.assertGreaterEqual(result["score"], 1)

        status = P.status_report(self.state_dir, shard_bits=self.bits)
        self.assertEqual(status["counts"]["done"], 1)
        self.assertEqual(status["results"]["by_type"], {"prefix_match": len(files)})

    def test_run_resumes_from_released_progress(self):
        P.claim_shard(
            self.state_dir, "node-a", shard=0, shard_bits=self.bits,
            lease_seconds=3600, now=NOW,
        )
        P.heartbeat_shard(
            self.state_dir, 0, "node-a", 512, shard_bits=self.bits,
            lease_seconds=3600, now=NOW + timedelta(minutes=1),
        )
        P.release_shard(
            self.state_dir, 0, "node-a", shard_bits=self.bits,
            now=NOW + timedelta(minutes=2), next_index=512,
        )

        code = self._run("node-b")
        self.assertEqual(code, 0)
        record = P.load_state(self.state_dir, 0, self.bits)
        self.assertEqual(record["status"], "done")
        self.assertEqual(record["owner"], "node-b")
        self.assertEqual(P.validate_state_root_errors(self.state_dir, shard_bits=self.bits), [])

        local_status = self.runs_dir / f"campaign-node-b-{record['shard']}" / "status.json"
        payload = json.loads(local_status.read_text(encoding="utf-8"))
        self.assertEqual(payload["start_index"], 512)
        self.assertEqual(payload["trials"], 512)
        self.assertEqual(payload["next_index"], 1024)

    def test_validate_cli(self):
        self.assertEqual(
            tool.main(["validate", "--state-dir", str(self.state_dir), "--shard-bits", str(self.bits)]),
            0,
        )


if __name__ == "__main__":
    unittest.main()
