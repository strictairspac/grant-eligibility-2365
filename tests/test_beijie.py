"""北街送牌场景验收：公布状态报准、送牌单班次/牌号、7 窗口 p95、
中断回执幂等重试与开门公布后商户可查。"""

import http.client
import json
import math
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from pathlib import Path
from urllib.parse import quote

from app.access import Actor
from app.domain.beijie import (
    ORDER_NO,
    ORIGINAL_NOTICE_ID,
    ORIGINAL_PLATES,
    NEW_NOTICES,
)
from app.errors import Conflict, Forbidden
from app.http_api import create_server
from tests.support import CatalogCase, EDITOR, PUBLISHER, VIEWER

VIEW_TOKEN = "bj-fixture-viewer-is-local-only-001"
EDIT_TOKEN = "bj-fixture-editor-is-local-only-002"
PUBLISH_TOKEN = "bj-fixture-publisher-is-local-only-003"

ORIGINAL_CODES = [item["code"] for item in ORIGINAL_PLATES]
NEW_CODES = [notice["plate"]["code"] for notice in NEW_NOTICES]


class BeijieScenarioTests(CatalogCase):
    def seed_case(self, actor=PUBLISHER):
        result = self.catalog.beijie.seed_case(actor)
        self.assertTrue(result["created"], result)
        return result

    def test_seed_reproduces_incident_and_report_corrects_1_to_8(self):
        seeded = self.seed_case()
        self.assertEqual(len(seeded["restore_receipts"]), 8)
        self.assertEqual(seeded["original_generation"], 1)
        self.assertEqual(
            seeded["restore_receipts"][0]["restored_plate_codes"], ORIGINAL_CODES)

        report = self.catalog.beijie.report(PUBLISHER)
        counts = report["counts"]
        self.assertEqual(counts["new_notices_registered"], 8)
        self.assertEqual(counts["new_notices_actually_published"], 0)
        self.assertEqual(counts["new_notices_pending_official_publication"], 8)
        self.assertEqual(counts["original_announcement_published"], 1)
        self.assertEqual(counts["plates_on_live_notices"], 4)

        statuses = {item["notice_id"]: item["publication_status"] for item in report["notices"]}
        self.assertEqual(statuses[ORIGINAL_NOTICE_ID], "published")
        for notice in NEW_NOTICES:
            self.assertEqual(statuses[notice["notice_id"]],
                             "registered_pending_opening", notice["notice_id"])

        detail = report["change_detail"]
        self.assertEqual(detail["reported_marked_published_count"], 8)
        self.assertEqual(detail["mark_progression"], list(range(1, 9)))
        self.assertTrue(detail["progression_is_1_to_8"])
        self.assertEqual(detail["mislabeled_new_notices"], 8)
        self.assertEqual(report["active_generation"], 1)

        # 重复初始化不产生第二套案卷
        again = self.catalog.beijie.seed_case(PUBLISHER)
        self.assertFalse(again["created"])

    def test_merchants_cannot_find_new_notices_before_opening(self):
        self.seed_case()
        empty = self.catalog.beijie.search_notices(VIEWER, "")
        self.assertEqual([item["notice_id"] for item in empty["items"]], [ORIGINAL_NOTICE_ID])
        found = self.catalog.beijie.search_notices(VIEWER, "北街 立面补贴 告示")
        ids = [item["notice_id"] for item in found["items"]]
        self.assertEqual(ids, [ORIGINAL_NOTICE_ID])
        self.assertFalse(any(notice["notice_id"] in ids for notice in NEW_NOTICES))

    def test_morning_delivery_list_is_early_shift_with_four_original_plates(self):
        self.seed_case()
        manifest = self.catalog.beijie.preview_manifest(PUBLISHER, "morning")
        self.assertEqual(manifest["单据名称"], "北街送牌单")
        self.assertEqual(manifest["班次"], "早班")
        self.assertEqual(manifest["班次代码"], "morning")
        self.assertEqual(manifest["随车牌号"], ORIGINAL_CODES)
        self.assertEqual(manifest["牌号数量"], 4)
        self.assertTrue(manifest["随车核对"]["逐张相符"])
        self.assertEqual(manifest["随车核对"]["核对代次"], 1)
        self.assertEqual([item["notice_id"] for item in manifest["未赶上本趟"]],
                         [notice["notice_id"] for notice in NEW_NOTICES])
        # 单据必须是合法 JSON（含中文键）
        encoded = json.dumps(manifest, ensure_ascii=False)
        self.assertIn("早班", encoded)
        self.assertIn("随车牌号", encoded)

        issued = self.catalog.beijie.issue_manifest(PUBLISHER, "morning",
                                                    key="bj-morning-order-key")
        self.assertEqual(issued["随车牌号"], ORIGINAL_CODES)
        order = self.catalog.beijie.change_order(PUBLISHER)
        self.assertIsNotNone(order["attachment"])
        self.assertEqual(order["attachment"]["班次"], "早班")
        self.assertEqual(order["attachment"]["随车牌号"], ORIGINAL_CODES)
        with self.catalog.store.transaction() as db:
            rows = db.execute(
                "SELECT shift FROM bj_delivery_orders WHERE order_no=?", (ORDER_NO,)).fetchall()
        self.assertEqual([row["shift"] for row in rows], ["morning"])

    def test_evening_manifest_after_opening_has_twelve_and_morning_stays_four(self):
        self.seed_case()
        # 公布前不能出具“公布后发车”的晚班单
        with self.assertRaises(Conflict):
            self.catalog.beijie.preview_manifest(PUBLISHER, "evening")

        published = self.catalog.beijie.publish_new_notices(PUBLISHER)
        self.assertTrue(published["created"])
        self.assertEqual(published["generation"], 2)
        self.assertEqual(published["published_at"], "09:00")
        self.assertEqual(published["report"]["counts"]["new_notices_actually_published"], 8)
        # 补贴办重复公布幂等
        again = self.catalog.beijie.publish_new_notices(PUBLISHER)
        self.assertFalse(again["created"])
        self.assertEqual(again["generation"], 2)

        evening = self.catalog.beijie.preview_manifest(PUBLISHER, "evening")
        self.assertEqual(evening["班次"], "晚班")
        self.assertEqual(evening["随车牌号"], ORIGINAL_CODES + NEW_CODES)
        self.assertEqual(evening["牌号数量"], 12)
        self.assertTrue(evening["随车核对"]["逐张相符"])
        self.assertEqual(evening["未赶上本趟"], [])

        # 早班车 08:30 发车时的集合不随后来的公布改变
        morning = self.catalog.beijie.preview_manifest(PUBLISHER, "morning")
        self.assertEqual(morning["班次"], "早班")
        self.assertEqual(morning["随车牌号"], ORIGINAL_CODES)

        found = self.catalog.beijie.search_notices(VIEWER, "北街 立面补贴 告示")
        self.assertEqual([item["notice_id"] for item in found["items"]],
                         [ORIGINAL_NOTICE_ID] + [n["notice_id"] for n in NEW_NOTICES])

    def test_interrupted_restore_retry_returns_identical_receipt_and_notices_become_visible(self):
        seeded = self.seed_case()
        # 1) 一张恢复回执已在服务端落账，但回执在途中中断（调用方未拿到响应）
        key = "bj-interrupted-restore-0001"
        notice_id = "BJ-XG-04"
        original_receipt = self.catalog.beijie.restore(
            PUBLISHER, ORDER_NO, notice_id, key)
        self.assertEqual(original_receipt["restored_announcement_id"], ORIGINAL_NOTICE_ID)
        self.assertEqual(original_receipt["restored_plate_codes"], ORIGINAL_CODES)
        self.assertTrue(original_receipt["receipt_checksum"])

        # 2) 补贴办随后在开门时正式公布 8 张新告示
        self.catalog.beijie.publish_new_notices(PUBLISHER)
        visible = self.catalog.beijie.search_notices(VIEWER, "")
        self.assertEqual(len(visible["items"]), 9)

        # 3) 印务员用同一键重试，拿到与原件完全一致的回执
        retried = self.catalog.beijie.restore(PUBLISHER, ORDER_NO, notice_id, key)
        self.assertEqual(retried, original_receipt)

        # 4) 幂等表、恢复明细、审计各只有一份
        with self.catalog.store.transaction() as db:
            requests_rows = db.execute(
                "SELECT COUNT(*) AS n FROM requests WHERE actor=? AND key=?",
                (PUBLISHER.name, key)).fetchone()["n"]
            item_rows = db.execute(
                "SELECT COUNT(*) AS n FROM bj_change_items WHERE order_no=? AND notice_id=? "
                "AND kind='restore_original'", (ORDER_NO, notice_id)).fetchone()["n"]
            audit_rows = db.execute(
                "SELECT COUNT(*) AS n FROM journal WHERE action=? AND details LIKE ?",
                ("beijie_restore_original", f'%"key":"{key}"%')).fetchone()["n"]
        self.assertEqual(requests_rows, 1)
        self.assertEqual(item_rows, 1)
        self.assertEqual(audit_rows, 1)

        # 5) 种子里 8 张补登各自的原始恢复回执，在公布后同键重试仍然逐字一致
        for index, receipt in enumerate(seeded["restore_receipts"], start=1):
            seed_key = f"bj-restore-{ORDER_NO}-{index:02d}"
            replayed = self.catalog.beijie.restore(
                PUBLISHER, ORDER_NO, f"BJ-XG-{index:02d}", seed_key)
            self.assertEqual(replayed, receipt)

    def test_concurrent_identical_restore_retries_share_one_receipt(self):
        self.seed_case()
        workers = 4
        gate = Barrier(workers)
        key = "bj-concurrent-restore-key"

        def retry(_):
            gate.wait(timeout=5)
            return self.catalog.beijie.restore(
                PUBLISHER, ORDER_NO, "BJ-XG-06", key)

        with ThreadPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(retry, range(workers)))
        self.assertEqual(results, [results[0]] * workers)
        with self.catalog.store.transaction() as db:
            self.assertEqual(db.execute(
                "SELECT COUNT(*) AS n FROM requests WHERE actor=? AND key=?",
                (PUBLISHER.name, key)).fetchone()["n"], 1)
            self.assertEqual(db.execute(
                "SELECT COUNT(*) AS n FROM journal WHERE action=? AND details LIKE ?",
                ("beijie_restore_original", f'%"key":"{key}"%')).fetchone()["n"], 1)

    def test_seven_windows_change_order_p95_within_30ms(self):
        self.seed_case()
        result = self.catalog.beijie.perf(PUBLISHER, windows=7, repeats=80)
        self.assertEqual(result["windows"], 7)
        self.assertEqual(result["queries"], 560)
        self.assertTrue(result["pass"], result)
        self.assertLessEqual(result["p95_ms"], 30.0, result)
        self.assertLess(result["p50_ms"], 15.0, result)

    def test_beijie_case_coexists_with_seeded_catalog(self):
        # 与 `app serve --seed` 共用同一库时：目录发布在先，北街案卷仍能正确初始化与出单
        self.assertEqual(self.seed(), 1)
        seeded = self.seed_case()
        self.assertTrue(seeded["created"])
        manifest = self.catalog.beijie.preview_manifest(PUBLISHER, "morning")
        self.assertEqual(manifest["班次"], "早班")
        self.assertEqual(manifest["随车牌号"], ORIGINAL_CODES)
        report = self.catalog.beijie.report(PUBLISHER)
        self.assertEqual(report["counts"]["new_notices_actually_published"], 0)
        # 既有 FAP 检索样例不受北街文档影响
        from tests.support import nonempty_example
        query, expected = nonempty_example()
        result = self.catalog.search(VIEWER, query)
        self.assertEqual(result["items"][0]["id"], expected)

    def test_role_gates_beijie_reads_and_writes(self):
        self.seed_case()
        with self.assertRaises(Forbidden):
            self.catalog.beijie.report(VIEWER)
        with self.assertRaises(Forbidden):
            self.catalog.beijie.change_order(VIEWER)
        # viewer 可以查已公布告示；editor 可看出单与重试；只有 publisher 能正式公布
        self.assertEqual(self.catalog.beijie.search_notices(VIEWER, "")["count"], 1)
        self.catalog.beijie.preview_manifest(EDITOR, "morning")
        self.catalog.beijie.restore(EDITOR, ORDER_NO, "BJ-XG-01", "editor-restore-key")
        with self.assertRaises(Forbidden):
            self.catalog.beijie.publish_new_notices(EDITOR)
        self.catalog.beijie.publish_new_notices(PUBLISHER)


class BeijieHttpTests(CatalogCase):
    def setUp(self):
        super().setUp()
        tokens = {VIEW_TOKEN: VIEWER, EDIT_TOKEN: EDITOR, PUBLISH_TOKEN: PUBLISHER}
        self.server = create_server(("127.0.0.1", 0), self.catalog, tokens)
        self.thread = threading.Thread(
            target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        self.thread.start()
        self.addCleanup(self.close_server)
        self.catalog.beijie.seed_case(PUBLISHER)

    def close_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(2)

    def request(self, verb, path, token=None, body=None, extra=None):
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        if body is not None:
            headers["Content-Type"] = "application/json"
        headers.update(extra or {})
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            connection.request(verb, path, json.dumps(body) if body is not None else None, headers)
            response = connection.getresponse()
            return response.status, json.loads(response.read())
        finally:
            connection.close()

    def test_http_beijie_endpoints_and_idempotent_replay(self):
        status, body = self.request("GET", "/v1/beijie/report")
        self.assertEqual(status, 401)
        status, body = self.request("GET", "/v1/beijie/report", VIEW_TOKEN)
        self.assertEqual(status, 403)
        status, report = self.request("GET", "/v1/beijie/report", PUBLISH_TOKEN)
        self.assertEqual(status, 200, report)
        self.assertEqual(report["counts"]["new_notices_actually_published"], 0)

        status, order = self.request("GET", "/v1/beijie/change-order", PUBLISH_TOKEN)
        self.assertEqual(status, 200)
        self.assertEqual(len(order["items"]), 16)

        status, manifest = self.request(
            "GET", "/v1/beijie/manifest?shift=morning", EDIT_TOKEN)
        self.assertEqual(status, 200, manifest)
        self.assertEqual(manifest["班次"], "早班")
        self.assertEqual(manifest["随车牌号"], ORIGINAL_CODES)

        status, notices = self.request(
            "GET", "/v1/beijie/notices?q=" + quote("北街 立面补贴 告示"), VIEW_TOKEN)
        self.assertEqual(status, 200)
        self.assertEqual([item["notice_id"] for item in notices["items"]], [ORIGINAL_NOTICE_ID])

        restore_body = {"order_no": ORDER_NO, "notice_id": "BJ-XG-02"}
        key = "http-interrupted-restore-key"
        headers = {"Idempotency-Key": key}
        status, receipt = self.request("POST", "/v1/beijie/restore", EDIT_TOKEN,
                                      restore_body, headers)
        self.assertEqual(status, 200, receipt)
        status, replay = self.request("POST", "/v1/beijie/restore", EDIT_TOKEN,
                                      restore_body, headers)
        self.assertEqual(status, 200)
        self.assertEqual(replay, receipt)
        status, _ = self.request("POST", "/v1/beijie/restore", VIEW_TOKEN,
                                  restore_body, headers)
        self.assertEqual(status, 403)

        status, published = self.request("POST", "/v1/beijie/publish-new", EDIT_TOKEN, {})
        self.assertEqual(status, 403)
        status, published = self.request("POST", "/v1/beijie/publish-new", PUBLISH_TOKEN, {})
        self.assertEqual(status, 200, published)
        status, notices = self.request(
            "GET", "/v1/beijie/notices?q=" + quote("北街 立面补贴 告示"), VIEW_TOKEN)
        self.assertEqual(status, 200)
        self.assertEqual(notices["count"], 9)

    def test_seven_http_windows_change_order_p95_under_30ms(self):
        samples = []
        gate = Barrier(7)

        def window(_):
            gate.wait(timeout=5)
            local = []
            for _ in range(25):
                started = time.perf_counter()
                status, _body = self.request("GET", "/v1/beijie/change-order", PUBLISH_TOKEN)
                local.append((time.perf_counter() - started) * 1000)
                self.assertEqual(status, 200)
            return local

        with ThreadPoolExecutor(max_workers=7) as pool:
            batches = list(pool.map(window, range(7)))
        samples = sorted(value for batch in batches for value in batch)
        p95 = samples[min(len(samples) - 1, int(math.ceil(0.95 * len(samples))) - 1)]
        self.assertLessEqual(p95, 30.0, {"p95_ms": round(p95, 3), "samples": len(samples)})


class BeijieCliArtifactTests(CatalogCase):
    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, "-m", "app", "--db", str(self.database), *args],
            capture_output=True, text=True, timeout=60)

    def cli(self, *args):
        return self.run_cli("--actor", "cli-clerk", "--role", "publisher", *args)

    def test_cli_artifacts_write_early_shift_manifest_and_report(self):
        out_dir = Path(self.database).parent / "deliverables"
        result = self.cli("beijie-artifacts", "--out-dir", str(out_dir))
        self.assertEqual(result.returncode, 0, result.stderr)
        summary = json.loads(result.stdout)
        self.assertEqual(summary["shift"], "早班")
        self.assertEqual(summary["随车牌号"], ORIGINAL_CODES)

        manifest = json.loads((out_dir / "北街送牌单.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["班次"], "早班")
        self.assertEqual(manifest["随车牌号"], ORIGINAL_CODES)
        report = json.loads((out_dir / "北街八张告示公布状态报告.json").read_text(encoding="utf-8"))
        self.assertEqual(report["counts"]["new_notices_actually_published"], 0)
        self.assertIn("早班", (out_dir / "北街送牌单.md").read_text(encoding="utf-8"))
        self.assertTrue((out_dir / "北街变更单.json").exists())

    def test_cli_perf_reports_pass(self):
        init = self.cli("beijie-init")
        self.assertEqual(init.returncode, 0, init.stderr)
        result = self.cli("beijie-perf", "--windows", "7", "--repeats", "20")
        self.assertEqual(result.returncode, 0, result.stderr)
        perf = json.loads(result.stdout)
        self.assertEqual(perf["windows"], 7)
        self.assertTrue(perf["pass"], perf)
        self.assertLessEqual(perf["p95_ms"], 30.0, perf)
