"""Structured local records for APTi: no network, credentials, or provider actions."""
import datetime as dt
import json
import re

from manual import SCHEMA, date, need, report, scalar

SCHEMA["billing"].update({
    "bill_total": ["당월 청구 총액", "money"], "previous_total": ["전월 청구 총액", "money"],
    "adjustment": ["조정·차감액", "money"], "carried_forward": ["이월액", "money"],
    "reserve_fund": ["장기수선충당금", "money"],
})
SCHEMA["energy"].update({
    "electricity_fee": ["전기요금", "money"], "water_fee": ["수도요금", "money"],
    "hot_water_fee": ["급탕요금", "money"], "heat_fee": ["난방요금", "money"],
    "gas": ["가스 사용량", "amount"], "gas_fee": ["가스요금", "money"],
    "gas_unit": ["가스 단위", "text"], "usage_vs_avg": ["평균 대비 사용량 (%)", "amount"],
})
SCHEMA["parking"].update({
    "enabled": ["서비스 이용 가능", "flag"], "reservations": ["예약제 운영", "flag"],
    "active": ["방문차량 주차 중", "flag"], "visitors": ["방문차량 수", "count"],
    "free_minutes": ["월 무료시간 (분)", "count"], "charged_minutes": ["월 정산시간 (분)", "count"],
})
SCHEMA["profile"].update({
    "resident_verified": ["입주민 인증", "flag"], "billing_mode": ["고지 방식", "text"],
    "management_type": ["관리 방식", "text"], "heating_type": ["난방 방식", "text"],
    "sign_in_method": ["공식 앱의 로그인 방식", "text"],
})

SOURCES = ("공식 고지서", "아파트아이 앱 직접 확인", "HA 기록", "K-APT 공공자료", "직접 입력", "아파트아이 서버")
VISIT_STATUS = ("예약 확인", "입차 확인", "출차 확인", "취소 확인", "미확인")
PAYMENT_STATUS = ("납부 완료", "미납", "자동이체 예정", "취소", "확인 필요")
UNITS = ("전기", "수도", "난방", "급탕", "가스", "공용관리비", "개별사용료", "장기수선충당금")
GROUPS = {
    "items": ["고지서 상세 항목", {
        "name": ["항목", "text"], "sub": ["세부항목", "text"], "code": ["항목 코드", "text"],
        "amount": ["당월 (원)", "money"], "previous": ["전월 (원)", "money"],
        "change": ["고지된 증감 (원)", "money"], "usage": ["사용량", "amount"],
        "unit": ["단위", "text"], "discount": ["할인 (원)", "money"],
    }],
    "payments": ["납부 이력", {
        "status": ["확인한 상태", PAYMENT_STATUS], "date": ["납부·처리일", "date"],
        "amount": ["금액 (원)", "money"], "method": ["납부 수단", "text"],
        "ref": ["구분용 별칭", "text"],
    }],
    "visits": ["방문차량 상세 기록", {
        "car": ["차량번호", "plate"], "date": ["방문일", "date"], "status": ["확인한 상태", VISIT_STATUS],
        "type": ["방문유형", "text"], "entry": ["입차 (한국 시간)", "stamp"], "exit": ["출차 (한국 시간)", "stamp"],
        "parked": ["주차시간 (분)", "count"], "discount": ["할인시간 (분)", "count"], "charged": ["정산시간 (분)", "count"],
        "fee": ["확인한 정산액 (원)", "money"], "slot": ["같은 날 여러 번 방문 시 구분용 별칭", "text"],
    }],
    "household": ["세대 차량 입·출차", {
        "vehicle": ["차량 별칭", "text"], "kind": ["구분", ("입차", "출차")], "stamp": ["확인 시각 (한국 시간)", "stamp"],
    }],
    "benchmark": ["K-APT 비교용 집계", {
        "scope": ["집계 범위", ("단지", "시군구", "시도", "전국")], "name": ["항목", UNITS],
        "amount": ["공개 금액 (원)", "money"], "usage": ["공개 사용량", "amount"], "unit": ["단위", "text"],
    }],
}
KEYS = {"items": ("name", "sub"), "payments": ("status", "date", "amount", "ref"),
        "visits": ("car", "date", "slot"), "household": ("vehicle", "kind", "stamp"),
        "benchmark": ("scope", "name")}
REQUIRED = {"items": ("name",), "payments": ("status",), "visits": ("car", "date", "status"),
            "household": ("vehicle", "kind", "stamp"), "benchmark": ("scope", "name")}
LIMIT = 1800

def stamp(v):
    need(isinstance(v, str) and re.fullmatch(r"20\d\d-\d\d-\d\dT\d\d:\d\d", v), "한국 시간의 날짜와 시·분을 입력하세요")
    date(v[:10])
    try:
        dt.datetime.fromisoformat(v)
    except ValueError:
        raise ValueError("올바른 날짜와 시각을 입력하세요") from None
    return v

def clean(value, kind):
    if isinstance(kind, tuple):
        need(value in kind, "기록 분류를 확인하세요")
        return value
    if kind == "stamp":
        return stamp(value)
    if kind == "plate":
        need(isinstance(value, str), "차량번호를 확인하세요")
        value = re.sub(r"\s+", "", value)
        need(re.fullmatch(r"[0-9]{2,3}[가-힣][0-9]{4}", value), "차량번호를 확인하세요")
        return value
    return scalar(value, kind)

def visit_check(row, month):
    entry, exit_ = row.get("entry"), row.get("exit")
    need(row["date"][:7] == month, "방문일의 기록월이 선택한 월과 다릅니다")
    need(not (entry and exit_) or entry <= exit_, "출차가 입차보다 빠릅니다")
    need(not (entry or exit_) or row["status"] not in ("예약 확인", "취소 확인"), "기록 상태와 입·출차 시각이 맞지 않습니다")
    need(not exit_ or row["status"] != "입차 확인", "출차 시각을 기록했다면 출차 상태로 입력하세요")

def prepare(packet):
    need(isinstance(packet, dict) and set(packet) <= {"version", "source", "months"} and
         type(packet.get("version")) is int and packet["version"] == 1, "기록 양식 버전 또는 항목을 확인하세요")
    source = packet.get("source")
    batches = packet.get("months")
    need(source in SOURCES and isinstance(batches, list) and 1 <= len(batches) <= 24, "자료 출처와 기록월을 확인하세요")
    staged, seen, count = [], set(), 0
    for pack in batches:
        need(isinstance(pack, dict) and set(pack) <= {"month", "summary", "rows"}, "알 수 없는 월별 항목입니다")
        month = date(pack.get("month"), month=True)
        need(month not in seen, "한 파일에 중복된 기록월이 있습니다")
        seen.add(month)
        summary = report(pack.get("summary", {}))
        sets = pack.get("rows", {})
        need(isinstance(sets, dict) and set(sets) <= GROUPS.keys(), "알 수 없는 이력 항목입니다")
        need(source != "K-APT 공공자료" or not any(summary.values()) and set(sets) <= {"benchmark"},
             "K-APT 자료는 단지·지역 집계에만 입력할 수 있습니다")
        out = {}
        for group, table in sets.items():
            schema = GROUPS[group][1]
            need(isinstance(table, list) and len(table) <= 120, "이력 항목마다 120행까지 가져올 수 있습니다")
            need(group != "benchmark" or source == "K-APT 공공자료", "비교용 집계는 K-APT 출처를 선택하세요")
            rows = {}
            for row in table:
                need(isinstance(row, dict) and set(row) <= schema.keys(), "이력 항목의 열을 확인하세요")
                values = {k: clean(v, schema[k][1]) for k, v in row.items() if v is not None}
                need(all(k in values for k in REQUIRED[group]), "필수 입력 항목이 빠졌습니다")
                if group == "items":
                    need(any(k in values for k in ("amount", "previous", "change", "usage", "discount")), "항목의 수치 한 개 이상을 입력하세요")
                if group == "benchmark":
                    need("amount" in values or "usage" in values, "공개 금액 또는 사용량을 입력하세요")
                if group == "household":
                    need(values["stamp"][:7] == month, "입·출차의 기록월이 선택한 월과 다릅니다")
                if group == "visits":
                    visit_check(values, month)
                key = json.dumps([values.get(k) for k in KEYS[group]], ensure_ascii=False, separators=(",", ":"))
                need(key not in rows, "같은 문서에 중복된 이력 행이 있습니다")
                rows[key] = values
            if rows:
                count += len(rows)
                out[group] = rows
        need(out or any(summary.values()), "가져올 값이 없습니다")
        staged.append((month, summary, out))
    return source, staged, count

def apply_records(db, packet, checked):
    source, staged, count = prepare(packet)
    records = db.get("combined_records", {})
    new = sum(k not in records.get(m, {}).get(g, {}) for m, _, sets in staged for g, rows in sets.items() for k in rows)
    need(sum(len(rows) for groups in records.values() for rows in groups.values()) + new <= LIMIT, "HA 이력 보관 한도에 도달했습니다")
    # Validate merged records before changing any month or receipt.
    through = checked[:16].replace(" ", "T")
    for m, _, sets in staged:
        for group, rows in sets.items():
            previous = records.get(m, {}).get(group, {})
            for key, row in rows.items():
                combined = {k: v for k, v in previous.get(key, {}).items() if k in GROUPS[group][1]}
                combined.update(row)
                if group == "visits":
                    visit_check(combined, m)
                    need(all(combined.get(k, "") <= through for k in ("entry", "exit")), "미래 시각을 실제 입·출차로 저장할 수 없습니다")
                if group == "household":
                    need(combined["stamp"] <= through, "미래 시각을 실제 입·출차로 저장할 수 없습니다")
                rows[key] = combined
    reports = db.setdefault("manual_reports", {})
    ledger = db.setdefault("combined_records", {})
    receipts = db.setdefault("combined_receipts", {})
    for m, summary, sets in staged:
        for group, fields in summary.items():
            reports.setdefault(m, {}).setdefault(group, {}).update(fields)
        for group, rows in sets.items():
            old = ledger.setdefault(m, {}).setdefault(group, {})
            for k, row in rows.items():
                old[k] = dict(row, source=source, recorded=checked)
        receipts[m] = {"source": source, "recorded": checked}
    return f"HA에 {len(staged)}개월 · 이력 {count}건 저장했습니다. 아파트아이 전송 없음."
