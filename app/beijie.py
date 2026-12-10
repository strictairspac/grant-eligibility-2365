"""北街送牌业务服务：补登案卷、公布状态报准、送牌单、幂等回执与并发查询。

设计要点与本仓库其余部分一致：

* 正式公布状态只认真实发布代次（``releases`` / ``release_documents`` / ``live``），
  变更明细上的旧“已公布”标记仅作为待纠正的历史误标保留；
* 恢复原公告的回执走 ``journal.once`` 的 (actor, key) 幂等表，中断后同键重试
  读回原始回执，且只产生一次业务效果与一条审计；
* 所有读路径使用 WAL 只读事务与索引化查询，支撑 7 窗口并发、p95 ≤ 30ms。
"""

from concurrent.futures import ThreadPoolExecutor
from math import ceil
from threading import Barrier
from time import perf_counter
import json
from pathlib import Path

from app import journal, policies, releases
from app.domain import beijie as rules
from app.domain.beijie import (
    BEIJIE_POLICY,
    BUSINESS_DATE,
    CASE_NO,
    EVENING,
    MANIFEST_ACTION,
    MORNING,
    MORNING_DEPARTURE_MINUTE,
    NEW_NOTICES,
    OPENING_PUBLICATION_MINUTE,
    ORDER_NO,
    ORIGINAL_NOTICE_ID,
    ORIGINAL_PLATES,
    ORIGINAL_PUBLICATION_MINUTE,
    ORIGINAL_TITLE,
    PUBLISH_ACTION,
    RESTORE_ACTION,
    SHIFT_MINUTES,
    STREET,
    assemble_manifest,
    clock_text,
)
from app.errors import BusinessError, Conflict, Missing
from app.inventory import ingest
from app.jsoncodec import digest, integer, load, text


def _notice_record(notice_id, title, role, plates, seq, extra=None):
    record = {
        "id": notice_id,
        "kind": "beijie_notice",
        "street": STREET,
        "notice_role": role,
        "title": title,
        "text": f"{STREET} 立面补贴 {title} 牌号 "
                + " ".join(code for code, _label in plates),
        "plate_codes": [code for code, _label in plates],
        "plate_labels": [label for _code, label in plates],
        "registered_seq": seq,
    }
    if extra:
        record.update(extra)
    return record


class BeijieService:
    def __init__(self, store):
        self.store = store

    # ------------------------------------------------------------------ seed
    def seed_case(self, actor):
        """按故事的“事发状态”落库：原公告已发布（4 牌），8 张新告示仅补登为草稿，
        每张补登各触发一次原公告恢复（带幂等回执）。幂等。"""
        actor.require("edit")
        with self.store.transaction(write=True) as db:
            if db.execute("SELECT 1 FROM bj_cases WHERE case_no=?", (CASE_NO,)).fetchone():
                return {"created": False, "case_no": CASE_NO, "order_no": ORDER_NO}

            db.execute(
                "INSERT INTO bj_cases(case_no,street,title,business_date,"
                "original_publication_minute,morning_departure_minute,"
                "opening_publication_minute,evening_departure_minute) VALUES (?,?,?,?,?,?,?,?)",
                (CASE_NO, STREET, "北街8张立面补贴告示补登与送牌", BUSINESS_DATE,
                 ORIGINAL_PUBLICATION_MINUTE, MORNING_DEPARTURE_MINUTE,
                 OPENING_PUBLICATION_MINUTE, rules.EVENING_DEPARTURE_MINUTE),
            )

            # 独立北街库没有任何发布时新建专用策略；若与目录库共用（如 serve --seed），
            # 则沿用当前生效策略与代次做 CAS，避免硬编码 expected=0 冲突。
            current_release = releases.active(db)
            if current_release is not None:
                revision = current_release["revision"]
                expected_generation = current_release["generation"]
            else:
                revision = policies.stage(db, BEIJIE_POLICY, actor.name)["revision"]
                expected_generation = 0
            original_plates = [(item["code"], item["label"]) for item in ORIGINAL_PLATES]
            ingest(db, [{
                "id": ORIGINAL_NOTICE_ID, "sequence": 1,
                "record": _notice_record(ORIGINAL_NOTICE_ID, ORIGINAL_TITLE, "original",
                                          original_plates, 0),
            }])
            original_release = releases.publish(
                db, revision, expected_generation, actor.name, "beijie_original_announcement")
            db.execute(
                "INSERT INTO bj_publications(generation,case_no,published_at_minute,actor,notice_ids) "
                "VALUES (?,?,?,?,?)",
                (original_release["generation"], CASE_NO, ORIGINAL_PUBLICATION_MINUTE,
                 actor.name, dump_json([ORIGINAL_NOTICE_ID])),
            )
            journal.append(db, actor.name, "beijie_seed", original_release["generation"],
                           {"case_no": CASE_NO, "original_plates": [c for c, _ in original_plates]})

            db.execute(
                "INSERT INTO bj_notices(notice_id,case_no,role,title,plate_codes,plate_labels,"
                "registered_seq,change_no,scheduled_publish_minute,legacy_marked_published,mark_step) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (ORIGINAL_NOTICE_ID, CASE_NO, "original", ORIGINAL_TITLE,
                 dump_json([c for c, _ in original_plates]),
                 dump_json([l for _c, l in original_plates]), 0, None, None, 0, None),
            )
            db.execute(
                "INSERT INTO bj_change_orders(order_no,case_no,street,title,total_new_notices,"
                "legacy_marked_count,status) VALUES (?,?,?,?,?,?,?)",
                (ORDER_NO, CASE_NO, STREET, "北街8张立面补贴告示补登变更单", len(NEW_NOTICES),
                 len(NEW_NOTICES), "supplemented_pending_opening_publication"),
            )

            receipts = []
            for notice in NEW_NOTICES:
                nid, seq = notice["notice_id"], notice["seq"]
                code, label = notice["plate"]["code"], notice["plate"]["label"]
                plates = [(code, label)]
                ingest(db, [{
                    "id": nid, "sequence": 1,
                    "record": _notice_record(nid, notice["title"], "new", plates, seq,
                                             {"scheduled_publish_at": clock_text(OPENING_PUBLICATION_MINUTE)}),
                }])
                change_no = db.execute(
                    "SELECT change_no FROM changes WHERE document_id=? ORDER BY change_no DESC LIMIT 1",
                    (nid,)).fetchone()[0]
                db.execute(
                    "INSERT INTO bj_notices(notice_id,case_no,role,title,plate_codes,plate_labels,"
                    "registered_seq,change_no,scheduled_publish_minute,legacy_marked_published,mark_step) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (nid, CASE_NO, "new", notice["title"], dump_json([code]), dump_json([label]),
                     seq, change_no, OPENING_PUBLICATION_MINUTE, 1, seq),
                )
                db.execute(
                    "INSERT INTO bj_change_items(order_no,notice_id,step,kind,change_no,"
                    "restore_key,legacy_marked_published) VALUES (?,?,?, 'supplement',?,?,1)",
                    (ORDER_NO, nid, seq, change_no, None),
                )
                key = f"bj-restore-{ORDER_NO}-{seq:02d}"
                payload = {"order_no": ORDER_NO, "notice_id": nid}

                def apply_restore(_db=db, _actor=actor, _nid=nid, _key=key):
                    notice_row = self._notice_by_id(_db, nid)
                    return self._apply_restore(_db, _actor, ORDER_NO, notice_row, _key)

                receipt = journal.once(db, actor.name, key, RESTORE_ACTION, payload, apply_restore)
                receipts.append(receipt)

            return {"created": True, "case_no": CASE_NO, "order_no": ORDER_NO,
                    "original_generation": original_release["generation"],
                    "restore_receipts": receipts}

    # ------------------------------------------------------------- read models
    def _case(self, db):
        row = db.execute("SELECT * FROM bj_cases WHERE case_no=?", (CASE_NO,)).fetchone()
        if row is None:
            raise Missing("北街案卷尚未初始化，请先运行 beijie-init")
        return dict(row)

    @staticmethod
    def _notice_dict(row):
        data = dict(row)
        data["plate_codes"] = load(data["plate_codes"])
        data["plate_labels"] = load(data["plate_labels"])
        data["legacy_marked_published"] = bool(data["legacy_marked_published"])
        return data

    def _notice_by_id(self, db, notice_id):
        row = db.execute("SELECT * FROM bj_notices WHERE notice_id=?", (notice_id,)).fetchone()
        if row is None:
            raise Missing("North Street notice does not exist")
        return self._notice_dict(row)

    def _publication_map(self, db):
        result = {}
        for row in db.execute("SELECT * FROM bj_publications WHERE case_no=?", (CASE_NO,)):
            for notice_id in load(row["notice_ids"]):
                result[notice_id] = {
                    "generation": row["generation"],
                    "published_at_minute": row["published_at_minute"],
                    "published_at": clock_text(row["published_at_minute"]),
                    "actor": row["actor"],
                }
        return result

    @staticmethod
    def _active_generation(db):
        current = releases.active(db)
        return (current["generation"] if current else 0), current

    def _report_locked(self, db, actor):
        self._case(db)
        generation, current = self._active_generation(db)
        live_ids = {row["document_id"] for row in db.execute(
            "SELECT document_id FROM release_documents WHERE generation=?", (generation,))} if generation else set()
        pub_map = self._publication_map(db)
        order = db.execute("SELECT * FROM bj_change_orders WHERE order_no=?", (ORDER_NO,)).fetchone()
        notices = [self._notice_dict(row) for row in db.execute(
            "SELECT * FROM bj_notices WHERE case_no=? ORDER BY registered_seq", (CASE_NO,))]

        items = []
        for notice in notices:
            in_live = notice["notice_id"] in live_ids
            if notice["role"] == "original":
                status = "published" if in_live else "not_in_live_release"
            else:
                status = "published" if in_live else "registered_pending_opening"
            items.append({
                "notice_id": notice["notice_id"],
                "role": notice["role"],
                "title": notice["title"],
                "plate_codes": notice["plate_codes"],
                "plate_labels": notice["plate_labels"],
                "registered_seq": notice["registered_seq"],
                "change_no": notice["change_no"],
                "legacy_marked_published": notice["legacy_marked_published"],
                "mark_step": notice["mark_step"],
                "publication_status": status,
                "officially_published": in_live,
                "official_publication": pub_map.get(notice["notice_id"]),
            })

        new_items = [item for item in items if item["role"] == "new"]
        new_published = sum(1 for item in new_items if item["officially_published"])
        original_published = sum(1 for item in items
                                 if item["role"] == "original" and item["officially_published"])
        plates_live = sum(len(item["plate_codes"]) for item in items if item["officially_published"])
        progression = [row[0] for row in db.execute(
            "SELECT step FROM bj_change_items WHERE order_no=? AND kind='supplement' "
            "ORDER BY step, item_no", (ORDER_NO,))]
        all_eight_live = new_published == len(NEW_NOTICES)

        if all_eight_live:
            headline = (f"8张补登新告示已随第 {generation} 代发布在开门时（"
                        f"{clock_text(OPENING_PUBLICATION_MINUTE)}）正式公布，商户可查；"
                        "原公告4张街牌继续有效。")
        else:
            headline = ("截至早班车发车（08:30），8张新告示均已补登但尚未正式公布，"
                        "当前生效代次仅含原公告及其4张街牌；变更明细“已公布1→8”为旧流程误标。")

        return {
            "case_no": CASE_NO,
            "street": STREET,
            "business_date": BUSINESS_DATE,
            "headline": headline,
            "decision_point": {
                "shift": MORNING,
                "shift_label": rules.SHIFT_LABELS[MORNING],
                "now_minute": MORNING_DEPARTURE_MINUTE,
                "now_text": clock_text(MORNING_DEPARTURE_MINUTE),
                "opening_publication_minute": OPENING_PUBLICATION_MINUTE,
                "opening_publication_text": clock_text(OPENING_PUBLICATION_MINUTE),
            },
            "active_generation": generation,
            "active_release_reason": current["reason"] if current else None,
            "notices": items,
            "counts": {
                "new_notices_registered": len(new_items),
                "new_notices_actually_published": new_published,
                "new_notices_pending_official_publication": len(new_items) - new_published,
                "original_announcement_published": original_published,
                "plates_on_live_notices": plates_live,
                "truthful_published_total_notices": original_published + new_published,
            },
            "change_detail": {
                "order_no": ORDER_NO,
                "reported_marked_published_count": order["legacy_marked_count"] if order else len(NEW_NOTICES),
                "mark_progression": progression,
                "progression_is_1_to_8": progression == list(range(1, len(NEW_NOTICES) + 1)),
                "mislabeled_new_notices": len(NEW_NOTICES) - new_published,
                "basis": "旧流程每补登一张新告示就恢复一次原公告，并把该恢复误记成新告示已公布，"
                         "变更明细上的已公布计数由1累加到8；恢复原公告不等于公布新告示。",
                "correction_rule": "每张新告示的公布状态以当前生效发布代次的 release_documents 快照、"
                                   "以及补贴办的正式公布记录为准；补登与变更明细标记均不能替代正式公布。",
            },
        }

    def report(self, actor):
        actor.require("preview")
        with self.store.transaction() as db:
            return self._report_locked(db, actor)

    def change_order(self, actor, order_no=None):
        """7 个窗口并发查询的“这批告示的变更单”读模型（索引化、只读）。"""
        actor.require("preview")
        order_no = text(order_no or ORDER_NO, "order_no", 80)
        with self.store.transaction() as db:
            order_row = db.execute("SELECT * FROM bj_change_orders WHERE order_no=?",
                                   (order_no,)).fetchone()
            if order_row is None:
                raise Missing("Change order does not exist")
            order = dict(order_row)
            generation, _current = self._active_generation(db)
            live_ids = {row["document_id"] for row in db.execute(
                "SELECT document_id FROM release_documents WHERE generation=?", (generation,))} if generation else set()
            pub_map = self._publication_map(db)
            item_rows = db.execute(
                "SELECT i.item_no,i.order_no,i.notice_id,i.step,i.kind,i.change_no,i.restore_key,"
                "i.legacy_marked_published,n.title AS notice_title,n.role AS notice_role,"
                "n.plate_codes AS plate_codes,n.registered_seq AS registered_seq "
                "FROM bj_change_items i JOIN bj_notices n ON n.notice_id=i.notice_id "
                "WHERE i.order_no=? ORDER BY i.step, i.item_no", (order_no,)).fetchall()
            items = []
            for row in item_rows:
                item = dict(row)
                item["legacy_marked_published"] = bool(item["legacy_marked_published"])
                item["plate_codes"] = load(item.pop("plate_codes"))
                item["actual_published_now"] = item["notice_id"] in live_ids
                item["official_publication"] = pub_map.get(item["notice_id"])
                items.append(item)
            manifest_row = db.execute(
                "SELECT shift,shift_label,departure_minute,as_of_generation,plate_codes,"
                "plate_count,manifest FROM bj_delivery_orders WHERE order_no=? "
                "ORDER BY CASE shift WHEN 'morning' THEN 0 ELSE 1 END, created DESC LIMIT 1",
                (order_no,)).fetchone()
            attachment = None
            if manifest_row is not None:
                attachment = {
                    "单据": "北街送牌单",
                    "班次": manifest_row["shift_label"],
                    "班次代码": manifest_row["shift"],
                    "发车时点": f"{BUSINESS_DATE} {clock_text(manifest_row['departure_minute'])}",
                    "核对代次": manifest_row["as_of_generation"],
                    "随车牌号": load(manifest_row["plate_codes"]),
                    "牌号数量": manifest_row["plate_count"],
                    "manifest": load(manifest_row["manifest"]),
                }
            return {"order": order, "active_generation": generation, "items": items,
                    "legacy_marked_count": order["legacy_marked_count"],
                    "attachment": attachment}

    # ------------------------------------------------------------- delivery
    def _generation_as_of(self, db, minute):
        row = db.execute(
            "SELECT generation FROM bj_publications WHERE case_no=? AND published_at_minute<=? "
            "ORDER BY published_at_minute DESC, generation DESC LIMIT 1", (CASE_NO, minute)).fetchone()
        return row["generation"] if row else None

    def _build_manifest(self, db, actor, shift, at_minute=None):
        self._case(db)
        if shift not in SHIFT_MINUTES:
            raise BusinessError("shift must be 'morning' or 'evening'")
        minute = SHIFT_MINUTES[shift] if at_minute is None else integer(at_minute, "at_minute", 0, 1439)
        generation = self._generation_as_of(db, minute)
        if generation is None:
            raise Conflict("该发车时点之前没有任何已公布代次，无法核对随车牌")
        published_rows = db.execute(
            "SELECT n.* FROM bj_notices n JOIN release_documents rd "
            "ON rd.generation=? AND rd.document_id=n.notice_id WHERE n.case_no=? "
            "ORDER BY n.registered_seq", (generation, CASE_NO)).fetchall()
        published_notices = [self._notice_dict(row) for row in published_rows]
        all_notices = [self._notice_dict(row) for row in db.execute(
            "SELECT * FROM bj_notices WHERE case_no=? ORDER BY registered_seq", (CASE_NO,))]
        if shift == EVENING:
            published_ids = {n["notice_id"] for n in published_notices}
            missing_new = [n["notice_id"] for n in NEW_NOTICES if n["notice_id"] not in published_ids]
            if missing_new:
                raise Conflict(
                    "晚班车在开门公布后发车，但8张新告示尚未进入发车时点的已公布代次",
                    details={"missing": missing_new, "as_of_generation": generation})
        return assemble_manifest(shift=shift, departure_minute=minute,
                                 as_of_generation=generation,
                                 published_notices=published_notices,
                                 all_notices=all_notices, actor=actor)

    def preview_manifest(self, actor, shift=MORNING, at_minute=None):
        actor.require("preview")
        with self.store.transaction() as db:
            return self._build_manifest(db, actor, shift, at_minute)

    def issue_manifest(self, actor, shift=MORNING, at_minute=None, key=None):
        """出具并把「北街送牌单」挂到变更单上；提供 key 时走幂等回执。"""
        actor.require("edit")
        with self.store.transaction(write=True) as db:
            def apply():
                manifest = self._build_manifest(db, actor, shift, at_minute)
                departure_minute = _minute_from_text(manifest["发车时点"])
                db.execute(
                    "INSERT INTO bj_delivery_orders(order_no,shift,shift_label,departure_minute,"
                    "as_of_generation,plate_codes,plate_count,manifest,request_key) "
                    "VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(order_no,shift) DO UPDATE SET "
                    "shift_label=excluded.shift_label,departure_minute=excluded.departure_minute,"
                    "as_of_generation=excluded.as_of_generation,plate_codes=excluded.plate_codes,"
                    "plate_count=excluded.plate_count,manifest=excluded.manifest,"
                    "request_key=excluded.request_key,created=CURRENT_TIMESTAMP",
                    (ORDER_NO, manifest["班次代码"], manifest["班次"], departure_minute,
                     manifest["随车核对"]["核对代次"], dump_json(manifest["随车牌号"]),
                     manifest["牌号数量"], dump_json(manifest), key))
                journal.append(db, actor.name, MANIFEST_ACTION,
                               manifest["随车核对"]["核对代次"],
                               {"shift": manifest["班次"], "plates": manifest["随车牌号"]})
                return manifest

            if key is None:
                return apply()
            key = text(key, "idempotency key", 96)
            payload = {"shift": shift, "at_minute": at_minute}
            return journal.once(db, actor.name, key, MANIFEST_ACTION, payload, apply)

    # ------------------------------------------------------------ publication
    def publish_new_notices(self, actor, at_minute=OPENING_PUBLICATION_MINUTE):
        """补贴办在开门时正式公布全部 8 张新告示（原公告 4 牌继续有效）。"""
        actor.require("publish")
        at_minute = integer(at_minute, "at_minute", 0, 1439)
        with self.store.transaction(write=True) as db:
            prior = db.execute(
                "SELECT * FROM bj_publications WHERE case_no=? ORDER BY generation DESC LIMIT 1",
                (CASE_NO,)).fetchone()
            if prior is not None and len(load(prior["notice_ids"])) == len(NEW_NOTICES) + 1:
                return {"created": False, "generation": prior["generation"],
                        "published_at": clock_text(prior["published_at_minute"]),
                        "report": self._report_locked(db, actor)}
            current = releases.active(db)
            expected = current["generation"] if current else 0
            revision = current["revision"] if current else 1
            release = releases.publish(db, revision, expected, actor.name, PUBLISH_ACTION)
            all_ids = [ORIGINAL_NOTICE_ID] + [n["notice_id"] for n in NEW_NOTICES]
            db.execute(
                "INSERT INTO bj_publications(generation,case_no,published_at_minute,actor,notice_ids) "
                "VALUES (?,?,?,?,?)",
                (release["generation"], CASE_NO, at_minute, actor.name, dump_json(all_ids)))
            journal.append(db, actor.name, PUBLISH_ACTION, release["generation"],
                           {"published": all_ids, "at": clock_text(at_minute)})
            return {"created": True, "generation": release["generation"],
                    "published_at": clock_text(at_minute),
                    "report": self._report_locked(db, actor)}

    # --------------------------------------------------------------- receipts
    def _restore_receipt(self, actor, order, notice, key, generation):
        fields = {
            "receipt_no": "BJ-HF-" + digest([key, order["order_no"], notice["notice_id"]])[:16],
            "action": RESTORE_ACTION,
            "order_no": order["order_no"],
            "case_no": order["case_no"],
            "trigger_notice_id": notice["notice_id"],
            "trigger_title": notice["title"],
            "restored_announcement_id": ORIGINAL_NOTICE_ID,
            "restored_announcement_title": ORIGINAL_TITLE,
            "restored_plate_codes": [item["code"] for item in ORIGINAL_PLATES],
            "restored_plate_labels": [item["label"] for item in ORIGINAL_PLATES],
            "original_publication_generation": generation,
            "scope": "仅恢复/确认原公告及其4张街牌继续有效，不代表8张新告示已正式公布",
            "actor": actor.name,
        }
        fields["receipt_checksum"] = digest({k: v for k, v in fields.items()
                                            if k != "receipt_checksum"})
        return fields

    def _apply_restore(self, db, actor, order_no, notice, key):
        order_row = db.execute("SELECT * FROM bj_change_orders WHERE order_no=?",
                               (order_no,)).fetchone()
        if order_row is None:
            raise Missing("Change order does not exist")
        order = dict(order_row)
        original_generation = self._generation_as_of(db, ORIGINAL_PUBLICATION_MINUTE) or 1
        receipt = self._restore_receipt(actor, order, notice, key, original_generation)
        # 每张补登对应一条恢复明细；同单同告示的恢复以回执键为准做幂等落账。
        db.execute(
            "INSERT INTO bj_change_items(order_no,notice_id,step,kind,change_no,restore_key,"
            "legacy_marked_published) VALUES (?,?,?, 'restore_original',?,?,0) "
            "ON CONFLICT(order_no,notice_id,kind) DO UPDATE SET restore_key=excluded.restore_key",
            (order_no, notice["notice_id"], notice.get("registered_seq", 0),
             notice.get("change_no"), key))
        journal.append(db, actor.name, RESTORE_ACTION, original_generation,
                       {"receipt_no": receipt["receipt_no"],
                        "notice_id": notice["notice_id"], "key": key})
        return receipt

    def restore(self, actor, order_no, notice_id, key):
        """印务员重试“恢复原公告”回执：同账号同键同内容读回原回执。"""
        actor.require("edit")
        order_no = text(order_no, "order_no", 80)
        notice_id = text(notice_id, "notice_id", 80)
        key = text(key, "idempotency key", 96)
        payload = {"order_no": order_no, "notice_id": notice_id}
        with self.store.transaction(write=True) as db:
            notice = self._notice_by_id(db, notice_id)
            if notice["case_no"] != CASE_NO:
                raise BusinessError("Notice does not belong to the North Street case")

            def apply():
                return self._apply_restore(db, actor, order_no, notice, key)

            return journal.once(db, actor.name, key, RESTORE_ACTION, payload, apply)

    # ---------------------------------------------------------- merchant read
    def search_notices(self, actor, query=""):
        actor.require("search")
        if not isinstance(query, str) or len(query) > 200:
            raise BusinessError("q must be a string of at most 200 characters")
        q = query.strip()
        with self.store.transaction() as db:
            active = releases.active(db)
            if active is None:
                raise Missing("北街案卷尚未发布")
            generation = active["generation"]
            live_ids = {row["document_id"] for row in db.execute(
                "SELECT document_id FROM release_documents WHERE generation=?", (generation,))}
            bj_ids = {row["notice_id"] for row in db.execute(
                "SELECT notice_id FROM bj_notices WHERE case_no=?", (CASE_NO,))}
            candidates = live_ids & bj_ids
            if q:
                from app.postings import lookup
                candidates &= set(lookup(db, generation, q))
            items = []
            for row in db.execute(
                    "SELECT * FROM bj_notices WHERE case_no=? ORDER BY registered_seq", (CASE_NO,)):
                notice = self._notice_dict(row)
                if notice["notice_id"] not in candidates:
                    continue
                items.append({
                    "notice_id": notice["notice_id"],
                    "title": notice["title"],
                    "role": notice["role"],
                    "plate_codes": notice["plate_codes"],
                    "plate_labels": notice["plate_labels"],
                    "generation": generation,
                })
            return {"street": STREET, "query": q, "generation": generation,
                    "count": len(items), "items": items}

    # ------------------------------------------------------------- performance
    def perf(self, actor, windows=7, repeats=100):
        """7 个窗口并发查询变更单，返回耗时百分位（阈值 p95 <= 30ms）。"""
        actor.require("preview")
        windows = integer(windows, "windows", 1, 32)
        repeats = integer(repeats, "repeats", 1, 5000)
        for _ in range(min(5, repeats)):
            self.change_order(actor, ORDER_NO)
        barrier = Barrier(windows)

        def worker(_index):
            barrier.wait(timeout=10)
            samples = []
            for _ in range(repeats):
                started = perf_counter()
                self.change_order(actor, ORDER_NO)
                samples.append((perf_counter() - started) * 1000.0)
            return samples

        with ThreadPoolExecutor(max_workers=windows) as pool:
            batches = list(pool.map(worker, range(windows)))
        latencies = sorted(value for batch in batches for value in batch)
        total = len(latencies)

        def percentile(ratio):
            rank = min(total, max(1, int(ceil(ratio * total))))
            return latencies[rank - 1]

        p95 = percentile(0.95)
        return {
            "target": "7 windows concurrent change-order queries",
            "windows": windows,
            "queries": total,
            "p50_ms": round(percentile(0.50), 3),
            "p95_ms": round(p95, 3),
            "p99_ms": round(percentile(0.99), 3),
            "max_ms": round(latencies[-1], 3),
            "threshold_ms": 30,
            "pass": p95 <= 30.0,
        }

    # -------------------------------------------------------------- artifacts
    def export_artifacts(self, actor, out_dir="deliverables"):
        actor.require("edit")
        seeded = self.seed_case(actor)
        report = self.report(actor)
        manifest = self.issue_manifest(actor, MORNING, key="bj-artifact-morning-20261210")
        order_view = self.change_order(actor)
        out_path = Path(out_dir)
        out_path.mkdir(parents=True, exist_ok=True)
        files = []

        def write_text(name, content):
            target = out_path / name
            target.write_text(content, encoding="utf-8")
            files.append(name)

        def write_json(name, value):
            write_text(name, json.dumps(value, ensure_ascii=False, indent=2) + "\n")

        write_json("北街送牌单.json", manifest)
        write_json("北街八张告示公布状态报告.json", report)
        write_json("北街变更单.json", order_view)
        write_text("北街送牌单.md", rules.render_manifest_markdown(manifest))
        write_text("北街八张告示公布状态报告.md", rules.render_report_markdown(report))
        return {
            "out_dir": str(out_path.resolve()),
            "files": files,
            "seed_created": seeded.get("created", False),
            "shift": manifest["班次"],
            "shift_code": manifest["班次代码"],
            "随车牌号": manifest["随车牌号"],
            "plate_count": manifest["牌号数量"],
            "counts": report["counts"],
            "headline": report["headline"],
        }


def dump_json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _minute_from_text(text):
    _date, clock = text.split(" ", 1)
    hour, minute = clock.split(":")
    return int(hour) * 60 + int(minute)
