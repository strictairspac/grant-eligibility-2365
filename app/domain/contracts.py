PROFILE = {"title": "沿街修缮·立面补贴轮次识别", "summary": "青桥街道七人商业街服务组把经营户邮件里的 FAP 与街景修缮俗称转换为正确的申报轮次，并附商户租赁权限与预算上限。",
           "direction": "查询改写与字典生效", "object": "商业街立面补贴咨询、门牌辖区与资金轮次词典", "outcome": "带轮次、俗称依据、预算上限和经营主体门槛的申报去向单",
           "workflow": ["08:30 导入北街与滨街的补贴窗口表。", "08:45 分开登记 FAP 的两种辖区语义。", "09:00 查找只提供缩写的商户咨询。", "09:10 补充街区、费用与经营主体。", "09:30 用真实邮件样例验证改写草稿。", "10:00 资金用完后关闭轮次，邮件仍可指向下期。"]}
RECORDS = [
    {"id": "G-N6", "kind": "grant", "program": "facade", "district": "north", "round": "winter", "opens": 70, "closes": 100, "status": "open", "max_cents": 600000, "eligible": ["owner", "tenant-approved"], "unspent": 2400000},
    {"id": "G-N7", "kind": "grant", "program": "facade", "district": "north", "round": "spring", "opens": 80, "closes": 110, "status": "open", "max_cents": 450000, "eligible": ["owner"], "unspent": 900000},
    {"id": "G-S3", "kind": "grant", "program": "accessible-front", "district": "shore", "round": "winter", "opens": 75, "closes": 108, "status": "open", "max_cents": 800000, "eligible": ["owner", "tenant-approved"], "unspent": 1600000},
    {"id": "G-N5", "kind": "grant", "program": "facade", "district": "north", "round": "autumn", "opens": 35, "closes": 80, "status": "open", "max_cents": 500000, "eligible": ["owner"], "unspent": 900000},
]
POLICY = {"dictionary": "D12", "aliases": {"fap": ["facade", "accessible-front"], "storefront repair": ["facade"], "沿街焕面": ["facade"], "shop ramp": ["accessible-front"], "无障碍门脸": ["accessible-front"]},
          "districts": ["north", "shore"], "actors": ["owner", "tenant-approved", "tenant-unapproved"]}
OTHER_POLICY = {**POLICY, "dictionary": "D13", "aliases": {**POLICY["aliases"], "front wall": ["facade"]}}
Q = {"text": "FAP", "district": "north", "day": 82, "actor_type": "owner", "quote_cents": 500000}
DEMOS = [(Q, "G-N6"), ({**Q, "district": "shore"}, "G-S3"), ({**Q, "text": "沿街焕面", "actor_type": "tenant-approved"}, "G-N6"), ({**Q, "district": None}, None), ({**Q, "quote_cents": 20, "round": "spring"}, "G-N7")]
COMMANDS = {"close_round": "停用一个资余额不足或停止收件的轮次。", "publish_aliases": "使用两条完整邮件样例验证新字典，然后启用新词条。"}
