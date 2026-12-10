"""北街立面补贴告示补登与送牌单的业务规则。

本模块只放无副作用的案卷常量、时间规则与送牌单装配/核对逻辑；
数据库读写在 ``app.beijie``。

时间一律用“当天分钟数”表示（08:30 == 510），业务日期固定为 2026-12-10。
故事里的关键时序：

* 08:00 原公告正式发布，含 4 张街牌（牌号 BJJP01–BJJP04）；
* 08:30 早班车现在发车（任务决策时点，早于开门公布）；
* 09:00 开门时补贴办正式公布全部 8 张补登新告示（每张对应一个新牌号）；
* 18:00 晚班车在公布后发车（反事实班次，可载 4+8 共 12 个牌号）。

北街今天只出一趟车。随车牌号必须与“发车当时已经正式公布”的告示逐张相符。
"""

from app.errors import Conflict

STREET = "北街"
BUSINESS_DATE = "2026-12-10"
CASE_NO = "BJ-CASE-20261210"
ORDER_NO = "BJ-BG-20261210-01"

ORIGINAL_PUBLICATION_MINUTE = 8 * 60          # 08:00 原公告发布
MORNING_DEPARTURE_MINUTE = 8 * 60 + 30        # 08:30 早班车现在发
OPENING_PUBLICATION_MINUTE = 9 * 60           # 09:00 开门正式公布 8 张新告示
EVENING_DEPARTURE_MINUTE = 18 * 60            # 18:00 晚班车（公布后）

MORNING = "morning"
EVENING = "evening"
SHIFT_LABELS = {MORNING: "早班", EVENING: "晚班"}
SHIFT_MINUTES = {MORNING: MORNING_DEPARTURE_MINUTE, EVENING: EVENING_DEPARTURE_MINUTE}

ORIGINAL_NOTICE_ID = "BJ-GG-2026-001"
ORIGINAL_TITLE = "北街沿街修缮立面补贴原公告"
ORIGINAL_PLATES = [
    {"code": "BJJP01", "label": "北街1号街牌"},
    {"code": "BJJP02", "label": "北街2号街牌"},
    {"code": "BJJP03", "label": "北街3号街牌"},
    {"code": "BJJP04", "label": "北街4号街牌"},
]

NEW_NOTICE_COUNT = 8
NEW_NOTICES = [
    {
        "notice_id": f"BJ-XG-{index:02d}",
        "seq": index,
        "title": f"北街立面补贴告示（补登第{index}张）",
        "plate": {"code": f"BJXG{index:02d}", "label": f"北街新告示牌第{index}号"},
    }
    for index in range(1, NEW_NOTICE_COUNT + 1)
]

# 仅用于让发布策略与倒排索引有合法字典；北街告示走专用商户查询，不参与 FAP 轮次引擎。
BEIJIE_POLICY = {
    "dictionary": "BJ-D12",
    "aliases": {},
    "districts": ["north"],
    "actors": ["owner", "tenant-approved"],
    "street": STREET,
}

RESTORE_ACTION = "beijie_restore_original"
REPORT_ACTION = "beijie_report"
MANIFEST_ACTION = "beijie_manifest"
PUBLISH_ACTION = "beijie_opening_publication"


def clock_text(minute):
    """当天分钟数 -> HH:MM。"""
    if type(minute) is not int or not 0 <= minute <= 24 * 60:
        raise ValueError("minute must be an integer within one day")
    return f"{minute // 60:02d}:{minute % 60:02d}"


def departure_label(shift):
    if shift not in SHIFT_LABELS:
        raise ValueError("shift must be 'morning' or 'evening'")
    return SHIFT_LABELS[shift]


def ordered_notice_rows(notices):
    """案卷顺序：原公告在前，8 张新告示按补登序号在后。"""
    return sorted(notices, key=lambda row: (0 if row.get("role") == "original" else 1,
                                           row.get("registered_seq", 0), row["notice_id"]))


def plates_of(notice):
    codes = notice.get("plate_codes")
    if isinstance(codes, str):
        import json
        codes = json.loads(codes)
    return list(codes or [])


def verify_cargo(published_notices, plate_codes):
    """核对随车牌号与发车时已公布告示逐张相符，返回证据链。

    规则：随车牌号集合必须恰好等于这些已公布告示授权的全部牌号（顺序一致、
    无多带、无漏带）。任何不一致都按版本/数据冲突处理，绝不出单。
    """
    expected = []
    evidence = []
    for notice in ordered_notice_rows(published_notices):
        for code in plates_of(notice):
            expected.append(code)
            evidence.append({
                "plate": code,
                "notice_id": notice["notice_id"],
                "title": notice.get("title", ""),
            })
    if plate_codes != expected:
        raise Conflict(
            "随车牌号与发车时已公布告示不逐张相符",
            details={"expected": expected, "actual": plate_codes},
        )
    return evidence


def assemble_manifest(*, shift, departure_minute, as_of_generation,
                     published_notices, all_notices, actor):
    """装配「北街送牌单」。published_notices 必须是发车时点已发布代次的成员。"""
    label = departure_label(shift)
    published_ids = {row["notice_id"] for row in published_notices}
    plate_codes = []
    published_block = []
    for notice in ordered_notice_rows(published_notices):
        codes = plates_of(notice)
        plate_codes.extend(codes)
        published_block.append({
            "notice_id": notice["notice_id"],
            "title": notice.get("title", ""),
            "role": notice.get("role", "new"),
            "牌号": codes,
        })
    evidence = verify_cargo(published_notices, plate_codes)
    missed = []
    for notice in ordered_notice_rows(all_notices):
        if notice["notice_id"] in published_ids:
            continue
        codes = plates_of(notice)
        missed.append({
            "notice_id": notice["notice_id"],
            "title": notice.get("title", ""),
            "牌号": codes,
            "原因": f"发车时点 {clock_text(departure_minute)} 该告示尚未正式公布"
                    f"（补贴办定在 {clock_text(OPENING_PUBLICATION_MINUTE)} 开门公布），"
                    "北街今天只出一趟车，未赶上本趟，等明天",
        })
    return {
        "单据名称": "北街送牌单",
        "单据编号": f"BJ-SPD-{BUSINESS_DATE.replace('-', '')}-{shift}",
        "街道": STREET,
        "变更单号": ORDER_NO,
        "业务日期": BUSINESS_DATE,
        "班次": label,
        "班次代码": shift,
        "发车时点": f"{BUSINESS_DATE} {clock_text(departure_minute)}",
        "随车牌号": plate_codes,
        "牌号数量": len(plate_codes),
        "随车核对": {
            "规则": "随车的牌要与发车时已经公布的告示逐张相符",
            "核对代次": as_of_generation,
            "已公布告示": published_block,
            "随车牌证据": evidence,
            "逐张相符": True,
        },
        "未赶上本趟": missed,
        "车次约束": "北街今天只出一趟车；没赶上这趟车的告示/牌号等明天",
        "出具人": getattr(actor, "name", str(actor)),
    }


def receipt_checksum(receipt_fields):
    from app.jsoncodec import digest
    return digest(receipt_fields)


def render_manifest_markdown(doc):
    lines = [
        "# 北街送牌单",
        "",
        f"- 单据编号：{doc['单据编号']}",
        f"- 街道：{doc['街道']}",
        f"- 变更单号：{doc['变更单号']}",
        f"- 业务日期：{doc['业务日期']}",
        f"- **班次：{doc['班次']}**",
        f"- 发车时点：{doc['发车时点']}",
        f"- **随车牌号（共 {doc['牌号数量']} 个牌号）："
        + "、".join(doc["随车牌号"]) + "**",
        "",
        "## 随车核对（与发车时已经公布的告示逐张相符）",
        "",
        f"核对代次：第 {doc['随车核对']['核对代次']} 代；逐张相符："
        + ("是" if doc["随车核对"]["逐张相符"] else "否"),
        "",
        "| 牌号 | 对应已公布告示 |",
        "|---|---|",
    ]
    evidence_by_plate = {item["plate"]: item for item in doc["随车核对"]["随车牌证据"]}
    labels = {}
    for block in doc["随车核对"]["已公布告示"]:
        for code in block["牌号"]:
            labels[code] = block["title"]
    for code in doc["随车牌号"]:
        title = labels.get(code, evidence_by_plate.get(code, {}).get("title", ""))
        lines.append(f"| {code} | {title} |")
    lines += ["", "## 未赶上本趟（等明天）", ""]
    missed = doc.get("未赶上本趟", [])
    if missed:
        lines += ["| 告示 | 牌号 | 说明 |", "|---|---|---|"]
        for item in missed:
            lines.append(f"| {item['notice_id']} {item['title']} | "
                         + "、".join(item["牌号"]) + f" | {item['原因']} |")
    else:
        lines.append("无。")
    lines += ["", f"车次约束：{doc['车次约束']}", f"出具人：{doc['出具人']}", ""]
    return "\n".join(lines)


def render_report_markdown(report):
    detail = report["change_detail"]
    counts = report["counts"]
    lines = [
        "# 北街 8 张立面补贴告示公布状态报告",
        "",
        f"- 业务日期：{report['business_date']}　街道：{report['street']}",
        f"- 决策时点：{report['decision_point']['now_text']}（{report['decision_point']['shift_label']}发车）；"
        f"补贴办开门正式公布时点：{report['decision_point']['opening_publication_text']}",
        f"- 当前生效发布代次：第 {report['active_generation']} 代"
        + (f"（{report['active_release_reason']}）" if report.get("active_release_reason") else ""),
        "",
        f"> 结论：{report['headline']}",
        "",
        "## 每张新告示的公布状态（以生效发布快照为准）",
        "",
        "| 告示ID | 名称 | 补登序号 | 关联牌号 | 准确公布状态 | 正式公布 | 变更明细旧标记 |",
        "|---|---|---|---|---|---|---|",
    ]
    status_text = {
        "published": "已正式公布（商户可查）",
        "registered_pending_opening": "已补登·待开门正式公布（未公布）",
        "not_in_live_release": "未在生效代次中",
    }
    for item in report["notices"]:
        official = "是" if item["officially_published"] else "否"
        legacy = "已标已公布" if item["legacy_marked_published"] else "—"
        lines.append(
            f"| {item['notice_id']} | {item['title']} | {item['registered_seq']} | "
            + "、".join(item["plate_codes"]) + f" | {status_text.get(item['publication_status'], item['publication_status'])} "
            f"| {official} | {legacy} |"
        )
    lines += [
        "",
        "## 准确计数",
        "",
        f"- 补登新告示：{counts['new_notices_registered']} 张",
        f"- 其中实际已正式公布：{counts['new_notices_actually_published']} 张",
        f"- 已补登但尚未正式公布：{counts['new_notices_pending_official_publication']} 张",
        f"- 已公布原公告：{counts['original_announcement_published']} 张（含 4 张街牌）",
        f"- 生效代次内已公布牌号合计：{counts['plates_on_live_notices']} 个",
        "",
        "## 变更明细误标核对",
        "",
        f"- 变更单号：{detail['order_no']}",
        f"- 明细上标成“已公布”的计数：{detail['reported_marked_published_count']} 张"
        f"（标记序列 {detail['mark_progression']}，即从 1 涨到 8："
        + ("是" if detail["progression_is_1_to_8"] else "否") + "）",
        f"- 与真相的差异：{detail['mislabeled_new_notices']} 张新告示被误标为已公布",
        f"- 成因：{detail['basis']}",
        f"- 纠正规则：{detail['correction_rule']}",
        "",
    ]
    return "\n".join(lines)
