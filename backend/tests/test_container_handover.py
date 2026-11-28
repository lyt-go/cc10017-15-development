"""容器交割账回归测试：托位借用、归还幂等、范围隔离与追溯。"""
from __future__ import annotations

import copy

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.seed import SEED_LEDGERS, SEED_ROWS
from app.store import store

client = TestClient(app)

SCOPE = {"项目编号": "PROJ-0001", "钻孔编号": "ZK-A1", "箱位编号": "BX-A1-01"}


@pytest.fixture(autouse=True)
def reset_store():
    """每个用例都从种子数据重新开始，避免动作流转互相污染。"""
    store._tables = {
        name: [copy.deepcopy(row) for row in rows]
        for name, rows in SEED_ROWS.items()
    }
    store._ledgers = {
        name: [copy.deepcopy(row) for row in rows]
        for name, rows in SEED_LEDGERS.items()
    }
    yield


def ledger(entry_id: int) -> dict:
    return store.find_ledger("container_handover", entry_id)


def slot() -> dict:
    return next(
        row for row in store.ledger_rows("container_slot")
        if (row["项目编号"], row["钻孔编号"], row["箱位编号"])
        == ("PROJ-0001", "ZK-A1", "BX-A1-01")
    )


def act(module: str, entry_id: int, action: str, **values):
    response = client.post(
        f"/api/{module}/{entry_id}/actions",
        json={"action": action, "values": values},
    )
    assert response.status_code == 200
    return response.json()


def apply_rock_slot():
    result = act("rock_sample", 4, "提交复核", 经办人="张工")
    assert result["ok"] is True
    result = act("rock_sample", 4, "申请占用公用托位", 经办人="张工", **SCOPE)
    assert result["ok"] is True
    return result


class TestLedgerBasics:
    def test_two_samples_share_box_in_different_cells(self):
        rock = ledger(1)
        soil = ledger(2)
        assert (rock["项目编号"], rock["钻孔编号"], rock["箱位编号"]) == (
            "PROJ-0001", "ZK-A1", "BX-A1-01")
        assert (soil["项目编号"], soil["钻孔编号"], soil["箱位编号"]) == (
            "PROJ-0001", "ZK-A1", "BX-A1-01")
        assert rock["存放格"] != soil["存放格"]
        assert rock["样品类型"] == "岩样"
        assert soil["样品类型"] == "土样"

    def test_same_box_name_in_neighbour_project_is_separate_scope(self):
        rows = client.get(
            "/api/container_handover/slots?box_id=BX-A1-01").json()["items"]
        assert len(rows) == 2
        assert {row["项目编号"] for row in rows} == {"PROJ-0001", "PROJ-0002"}
        assert all(row["id"] != 3 or row["项目编号"] != "PROJ-0001" for row in rows)

    def test_unreturned_items_keep_original_borehole(self):
        payload = client.get(
            "/api/container_handover/unreturned?project_id=PROJ-0001").json()
        samples = {item["样品编号"]: item for item in payload["items"]}
        assert samples["YS-A1-02"]["原始取样孔"] == "ZK-A1"
        assert samples["TY-A1-04"]["原始取样孔"] == "ZK-A1"
        assert all(item["未返还件数"] > 0 for item in payload["items"])


class TestReviewReceipt:
    def test_review_receipt_states_release_not_done(self):
        result = act("rock_sample", 4, "提交复核", 经办人="张工")
        assert result["ok"] is True
        details = result["details"]
        assert details["释放是否完成"] is False
        assert details["未返还件数"] == 1
        assert details["原始取样孔"] == "ZK-A1"
        assert result["entry"]["status"] == "已复核"

    def test_review_receipt_states_release_done_when_returned(self):
        act("rock_sample", 4, "提交复核", 经办人="张工")
        act("container_handover", 1, "归还", 经办人="张工",
            归还流水号="GH-1", 件数=1)
        result = act("rock_sample", 4, "提交复核", 经办人="张工")
        assert result["details"]["释放是否完成"] is True


class TestSlotBorrowing:
    def test_rock_must_review_before_applying_slot(self):
        result = act("rock_sample", 4, "申请占用公用托位", 经办人="张工", **SCOPE)
        assert result["ok"] is False
        assert "提交复核" in result["message"]

    def test_apply_requires_full_scope(self):
        act("rock_sample", 4, "提交复核", 经办人="张工")
        result = act("rock_sample", 4, "申请占用公用托位",
                     经办人="张工", 项目编号="PROJ-0001", 箱位编号="BX-A1-01")
        assert result["ok"] is False
        assert "钻孔编号" in result["message"]
        assert result["details"]["交割范围完整"] is False

    def test_apply_rejects_partial_or_foreign_scope(self):
        act("rock_sample", 4, "提交复核", 经办人="张工")
        partial = act("rock_sample", 4, "申请占用公用托位",
                      经办人="张工", 项目编号="PROJ-0001")
        assert partial["ok"] is False
        assert partial["details"]["缺少范围字段"] == ["钻孔编号", "箱位编号"]
        foreign = act("rock_sample", 4, "申请占用公用托位",
                      经办人="张工", 项目编号="PROJ-0002",
                      钻孔编号="ZK-B1", 箱位编号="BX-A1-01")
        assert foreign["ok"] is False
        assert "同号箱" in foreign["message"]

    def test_slot_has_single_holder(self):
        applied = apply_rock_slot()
        assert applied["details"]["托位归属"] == "本单"
        assert applied["details"]["托位归属样品编号"] == "YS-A1-02"
        assert slot()["托位状态"] == "已占用"
        assert slot()["调阅状态"] == "生效"
        assert slot()["占用交割单号"] == "JJ-2026-0001"

    def test_borrower_is_told_which_item_must_stay(self):
        applied = apply_rock_slot()
        retained = applied["details"]["需留存清单"]
        assert [item["样品编号"] for item in retained] == ["YS-A1-02", "TY-A1-04"]
        assert {item["存放格"] for item in retained} == {"A格", "B格"}
        assert all(item["原始取样孔"] == "ZK-A1" for item in retained)

    def test_soil_registration_loses_slot_while_rock_inventory_pending(self):
        apply_rock_slot()
        result = act("soil_sample", 6, "送检登记", 经办人="李工")
        assert result["ok"] is False
        details = result["details"]
        assert details["托位归属"] == "YS-A1-02"
        assert details["本次借用结果"] == "未获托位"
        assert details["保管员安排"]
        # 另一经办人仍可凭原样品办理下一次发样
        assert "下一次发样" in details["另一经办人可继续办理"]
        assert store.find("soil_sample", 6)["status"] == "已取样"

    def test_soil_registration_gets_slot_when_free(self):
        result = act("soil_sample", 6, "送检登记", 经办人="李工")
        assert result["ok"] is True
        assert result["details"]["本次借用结果"] == "已借用公用托位"
        assert slot()["占用样品编号"] == "TY-A1-04"
        assert store.find("soil_sample", 6)["status"] == "已送检"

    def test_slot_cannot_be_free_and_under_active_review(self):
        slot()["托位状态"] = "可分配"
        slot()["调阅状态"] = "生效"
        slot()["调阅交割单号"] = "JJ-2026-0001"
        result = act("soil_sample", 6, "送检登记", 经办人="李工")
        assert result["ok"] is False
        assert "箱位状态冲突" in result["message"]
        assert result["details"]["箱位状态一致"] is False

    def test_inconsistent_slot_is_not_settled_on_return(self):
        slot()["托位状态"] = "可分配"
        slot()["调阅状态"] = "生效"
        slot()["调阅交割单号"] = "JJ-2026-0001"
        result = act("container_handover", 1, "归还", 经办人="张工",
                     归还流水号="GH-009", 件数=1)
        assert result["ok"] is True
        assert result["details"]["箱位结算"] == "箱位状态冲突，未结算"
        assert ledger(1)["已返还件数"] == 1
        assert slot()["调阅状态"] == "生效"

    def test_neighbour_box_is_not_released_by_name(self):
        apply_rock_slot()
        neighbour_before = copy.deepcopy(
            next(row for row in store.ledger_rows("container_slot")
                 if row["项目编号"] == "PROJ-0002"))
        result = act("container_handover", 1, "释放公用托位",
                     经办人="张工", 项目编号="PROJ-0002",
                     钻孔编号="ZK-B1", 箱位编号="BX-A1-01")
        assert result["ok"] is False
        assert "同号箱" in result["message"]
        neighbour_after = next(
            row for row in store.ledger_rows("container_slot")
            if row["项目编号"] == "PROJ-0002")
        assert neighbour_after == neighbour_before

    def test_release_requires_all_items_returned(self):
        apply_rock_slot()
        result = act("container_handover", 1, "释放公用托位", 经办人="张工", **SCOPE)
        assert result["ok"] is False
        assert "实物未全部返还" in result["message"]
        assert result["details"]["原始取样孔"] == "ZK-A1"


class TestReturnSettlement:
    def test_same_return_flow_settles_slot_once(self):
        apply_rock_slot()
        first = act("container_handover", 1, "归还", 经办人="张工",
                    归还流水号="GH-001", 件数=1)
        assert first["ok"] is True
        assert first["details"]["箱位结算"] == "已结算"
        assert slot()["托位状态"] == "可分配"
        assert slot()["调阅状态"] == "无"

        # 并发重放同一笔归还
        second = act("container_handover", 1, "归还", 经办人="张工",
                     归还流水号="GH-001", 件数=1)
        assert second["ok"] is True
        assert second["details"]["幂等"] is True
        assert second["details"]["箱位结算"] == "未重复结算"
        assert second["details"]["已返还件数"] == 1
        assert slot()["已结算归还流水"] == ["GH-001"]

    def test_partial_return_cannot_be_recalculated_as_full(self):
        row = ledger(1)
        row["留存件数"] = 2
        apply_rock_slot()
        partial = act("container_handover", 1, "归还", 经办人="张工",
                      归还流水号="GH-002", 件数=1)
        assert partial["ok"] is True
        assert partial["details"]["未返还件数"] == 1
        assert row["status"] == "部分归还"

        recalculated = act("container_handover", 1, "批次重算", 经办人="保管员")
        assert recalculated["ok"] is True
        assert recalculated["details"]["重算后已返还件数"] == 1
        assert recalculated["details"]["未返还件数"] == 1
        assert recalculated["details"]["箱位结算"] == "部分归还，不得重算成全箱归还"
        assert row["status"] == "部分归还"
        assert slot()["托位状态"] == "已占用"

    def test_over_return_is_rejected(self):
        act("rock_sample", 4, "提交复核", 经办人="张工")
        result = act("container_handover", 1, "归还", 经办人="张工",
                     归还流水号="GH-003", 件数=2)
        assert result["ok"] is False
        assert "不能超过未返还件数" in result["message"]


class TestDispatchContinuation:
    def test_unaccepted_inspector_can_dispatch_again_with_original_sample(self):
        apply_rock_slot()
        denied = act("soil_sample", 6, "送检登记", 经办人="李工")
        assert denied["ok"] is False

        dispatch = act("container_handover", 2, "发样", 经办人="李工")
        assert dispatch["ok"] is True
        assert dispatch["details"]["发样次数"] == 1
        assert dispatch["details"]["原始取样孔"] == "ZK-A1"
        assert dispatch["details"]["遗留实物"] == 1
        assert dispatch["details"]["接单人"] == ""

        accepted = act("container_handover", 2, "接单", 经办人="李工")
        assert accepted["ok"] is True
        blocked = act("container_handover", 2, "发样", 经办人="李工")
        assert blocked["ok"] is False
        assert "已被接单" in blocked["message"]

    def test_reviewed_rock_can_be_dispatched_again(self):
        act("rock_sample", 4, "提交复核", 经办人="张工")
        result = act("container_handover", 1, "发样", 经办人="周送检")
        assert result["ok"] is True
        assert result["details"]["发样次数"] == 1
        assert result["details"]["原始取样孔"] == "ZK-A1"


class TestLedgerListing:
    def test_handover_list_filters_by_scope(self):
        payload = client.get(
            "/api/container_handover?项目编号=PROJ-0001&箱位编号=BX-A1-01").json()
        assert payload["total"] == 2

    def test_unknown_scope_does_not_leak_neighbour(self):
        payload = client.get(
            "/api/container_handover?项目编号=PROJ-0002&箱位编号=BX-A1-01").json()
        assert payload["total"] == 1
        assert payload["items"][0]["样品编号"] == "TY-B1-01"
