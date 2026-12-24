"""HA-local record schemas. No provider login, traffic, or consent handling."""
import datetime as dt
import math
import re

SCHEMA = {
    "billing": {
        "due_amount": ["납부 대상 금액", "money"], "discount": ["총 할인액", "money"],
        "due_date": ["납부 마감일", "date"], "paid": ["납부 완료", "flag"],
        "autopay": ["자동이체", "flag"], "paid_date": ["실제 납부일", "date"],
        "paid_amount": ["실제 납부액", "money"], "next_bill": ["다음 청구월", "month"],
        "cash": ["보유 캐시", "money"], "coupons": ["보유 쿠폰 수", "count"],
        "discount_month": ["자동할인 예정월", "month"],
    },
    "energy": {
        "own": ["우리 집 에너지 요금", "money"], "average": ["단지 평균 에너지 요금", "money"],
        "electricity": ["전기사용량 (kWh)", "amount"], "water": ["수도사용량 (m³)", "amount"],
        "hot_water": ["온수사용량 (m³)", "amount"], "heat": ["난방 사용량", "amount"],
        "heat_unit": ["난방 단위", "text"],
    },
    "parking": {
        "remaining": ["잔여 무료시간 (분)", "count"], "parked": ["누적 주차시간 (분)", "count"],
        "expected_fee": ["예상 주차요금", "money"], "base_minutes": ["기본 주차시간 (분)", "count"],
        "base_fee": ["기본요금", "money"], "reservable": ["예약 가능", "flag"],
        "operation": ["주차 서비스 운영 단지", "flag"], "applied": ["이용 신청 완료", "flag"],
        "saturday": ["토요일 예외", "flag"], "sunday": ["일요일 예외", "flag"],
        "holiday": ["공휴일 예외", "flag"],
    },
    "profile": {
        "complex": ["단지 이름", "text"], "complex_code": ["단지 코드", "text"],
        "area": ["전용면적 (m²)", "amount"], "electronic_bill": ["전자고지", "flag"],
    },
}

def need(ok, message):
    if not ok:
        raise ValueError(message)

def date(value, month=False):
    need(isinstance(value, str), "날짜가 올바르지 않습니다")
    pattern = r"20\d{2}-(0[1-9]|1[0-2])" + ("" if month else r"-(0[1-9]|[12]\d|3[01])")
    need(re.fullmatch(pattern, value), "날짜 형식을 확인하세요")
    try:
        dt.date.fromisoformat(value + "-01" if month else value)
    except ValueError:
        raise ValueError("존재하지 않는 날짜입니다") from None
    return value

def scalar(v, kind):
    if kind == "flag":
        need(type(v) is bool, "예 또는 아니오를 선택하세요")
    elif kind in ("date", "month"):
        return date(v, month=kind == "month")
    elif kind in ("money", "count", "amount"):
        need(type(v) in ((int, float) if kind == "amount" else (int,)), "숫자 형식을 확인하세요")
        need(-999_999_999 <= v <= 999_999_999 and math.isfinite(v), "숫자 범위를 확인하세요")
        need(kind == "money" or v >= 0, "수량 또는 사용량을 확인하세요")
    else:
        need(isinstance(v, str) and 0 < len(v.strip()) <= 60 and not any(ord(c) < 32 for c in v), "문자 입력을 확인하세요")
        v = v.strip()
    return v

def report(values):
    need(isinstance(values, dict) and set(values) <= SCHEMA.keys(), "알 수 없는 기록 분류입니다")
    out = {}
    for group, fields in values.items():
        schema = SCHEMA[group]
        need(isinstance(fields, dict) and set(fields) <= schema.keys(), "알 수 없는 기록 항목입니다")
        out[group] = {k: scalar(v, schema[k][1]) for k, v in fields.items() if v is not None}
    return out

STAGES = ("예약 확인", "입차", "출차", "취소 확인")

def parking_row(record):
    keys = {"car", "date", "status", "arrival", "exit", "parked", "discount", "charged"}
    need(isinstance(record, dict) and set(record) <= keys, "알 수 없는 방문 기록 항목입니다")
    car = re.sub(r"\s+", "", record.get("car", ""))
    need(re.fullmatch(r"[0-9]{2,3}[가-힣][0-9]{4}", car), "차량번호를 확인하세요")
    when = date(record.get("date"))
    status = record.get("status")
    need(status in STAGES, "방문 상태를 확인하세요")
    row = dict(car=car, date=when, status=status)
    stamps = []
    for k in ("arrival", "exit"):
        v = record.get(k)
        if not v:
            stamps.append(None)
            continue
        need(isinstance(v, str) and re.fullmatch(r"20\d\d-\d\d-\d\dT\d\d:\d\d", v), "입·출차 시각 형식을 확인하세요")
        try:
            stamps.append(dt.datetime.fromisoformat(v))
        except ValueError:
            raise ValueError("입·출차 시각을 확인하세요") from None
        row[k] = v
    a, b = stamps
    need(not b or a and a <= b, "출차는 입차 이후여야 합니다")
    need((status in ("예약 확인", "취소 확인") and not a) or (status == "입차" and a and not b) or (status == "출차" and a and b),
         "방문 상태와 입·출차 기록이 맞지 않습니다")
    for k in ("parked", "discount", "charged"):
        if record.get(k) is not None:
            row[k] = scalar(record[k], "count")
    return row

def apply(db, action, data, today):
    reports = db.setdefault("manual_reports", {})
    visits = db.setdefault("manual_visits", {})
    if action == "manual-report":
        m = date(data.get("month"), month=True)
        values = report(data.get("value"))
        # Explicit form replacement is month-scoped; other months and ledgers are untouched.
        reports[m] = values
        return "상세 기록을 HA에 저장했습니다."
    if action == "manual-visit":
        r = parking_row(data.get("row"))
        k = r["car"] + "@" + r["date"]
        existing = visits.get(k, {})
        # Never turn an observed entry/exit into a reservation by accident.
        allowed = {"예약 확인": STAGES, "입차": ("입차", "출차"), "출차": ("출차",), "취소 확인": ("취소 확인", "예약 확인")}
        need("status" not in existing or r["status"] in allowed[existing["status"]], "이미 입·출차가 기록된 차량입니다")
        need(k in visits or len(visits) < 2000, "방문 기록 보관 한도에 도달했습니다")
        visits[k] = r
        return "공식 앱에서 직접 확인한 방문 기록을 HA에 저장했습니다."
    if action == "manual-cancel":
        need(data.get("confirmed") is True, "공식 앱에서 취소 완료를 먼저 확인하세요")
        keys = data.get("keys")
        need(isinstance(keys, list) and 0 < len(keys) <= 31 and all(isinstance(k, str) for k in keys) and len(set(keys)) == len(keys),
             "1~31건의 서로 다른 예약을 선택하세요")
        rows = [visits.get(k) for k in keys]
        need(all(r and r["status"] == "예약 확인" and r["date"] >= str(today) for r in rows), "오늘 이후 확인된 예약만 기록할 수 있습니다")
        for k in keys:
            visits[k]["status"] = "취소 확인"
        return f"공식 앱에서 직접 취소한 {len(keys)}건을 기록했습니다. 서버 전송은 없습니다."
    raise ValueError("알 수 없는 기록 작업입니다")
