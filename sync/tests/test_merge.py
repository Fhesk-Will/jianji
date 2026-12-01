"""换机合并纯函数测试（无需 PG）。

规则：按 id 并集；同 id 取 updatedAtEpochMs 较大者，平局取传入；
墓碑随记录走，删除不会被旧数据复活。
"""

import sys
from pathlib import Path

SYNC_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SYNC_ROOT))

from app import sync  # noqa: E402


def rec(rid: str, ts: int, note: str = "n", deleted: bool = False,
        amount: int = 100) -> dict:
    return {
        "id": rid, "type": "EXPENSE", "amountMinor": amount,
        "categoryId": "cat-food", "dateEpochDay": 20000, "note": note,
        "createdAtEpochMs": ts - 10, "updatedAtEpochMs": ts,
        "isDeleted": deleted,
    }


def cat(cid: str, ts: int, deleted: bool = False) -> dict:
    return {
        "id": cid, "name": "餐饮", "emoji": "🍜", "type": "EXPENSE",
        "parentId": None, "sortOrder": 0, "updatedAtEpochMs": ts,
        "isDeleted": deleted,
    }


def snap(records: list, categories: list, exported: int = 1) -> dict:
    return {"version": 1, "exportedAtEpochMs": exported,
            "records": records, "categories": categories}


def by_id(items: list) -> dict:
    return {i["id"]: i for i in items}


def test_disjoint_union_both_sides() -> None:
    server = snap([rec("a", 100)], [cat("cat-a", 100)])
    incoming = snap([rec("b", 200)], [cat("cat-b", 200)])
    merged = sync.merge_snapshot(server, incoming)
    assert set(by_id(merged["records"])) == {"a", "b"}
    assert set(by_id(merged["categories"])) == {"cat-a", "cat-b"}
    assert merged["version"] == 1
    assert merged["exportedAtEpochMs"] == 1  # 时间戳取传入


def test_same_id_newer_updated_at_wins() -> None:
    server = snap([rec("a", 100, note="旧", amount=100)], [])
    incoming = snap([rec("a", 200, note="新", amount=999)], [])
    merged = sync.merge_snapshot(server, incoming)
    assert by_id(merged["records"])["a"]["note"] == "新"

    # 服务端更新：传入较旧不覆盖
    merged2 = sync.merge_snapshot(incoming, server)
    assert by_id(merged2["records"])["a"]["note"] == "新"


def test_tie_prefers_incoming() -> None:
    server = snap([rec("a", 100, note="服务端")], [])
    incoming = snap([rec("a", 100, note="传入")], [])
    merged = sync.merge_snapshot(server, incoming)
    assert by_id(merged["records"])["a"]["note"] == "传入"


def test_tombstone_not_resurrected() -> None:
    server = snap([rec("a", 300, deleted=True)], [])
    incoming = snap([rec("a", 100, deleted=False)], [])
    merged = sync.merge_snapshot(server, incoming)
    assert by_id(merged["records"])["a"]["isDeleted"] is True

    # 反向：新设备已删，服务器还是活副本 → 墓碑生效
    merged2 = sync.merge_snapshot(incoming, server)
    assert by_id(merged2["records"])["a"]["isDeleted"] is True
