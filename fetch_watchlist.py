import datetime
import io
import os
import FinanceDataReader as fdr
import pandas as pd
import requests

SHEET_CSV_URL = os.environ.get("SHEET_CSV_URL", "").strip()
MA_WINDOWS = [5, 10, 20, 60, 120, 200]


def load_watchlist_from_sheet(url: str) -> list[dict[str, str]]:
    if not url:
        raise RuntimeError("SHEET_CSV_URL 환경변수가 설정되지 않았습니다.")

    res = requests.get(url, timeout=15)
    res.raise_for_status()
    res.encoding = "utf-8"

    df = pd.read_csv(io.StringIO(res.text), dtype=str)
    df.columns = [str(c).strip().lower() for c in df.columns]

    targets = []
    for _, row in df.iterrows():
        raw_code = str(row.get("code", "")).strip()
        if not raw_code or raw_code.lower() == "nan":
            continue

        code = raw_code.zfill(6) if raw_code.isdigit() else raw_code
        enabled_val = str(row.get("enabled", "true")).strip().lower()

        if enabled_val in ("1", "true", "y", "yes", "on", "사용"):
            name = str(row.get("name", "")).strip()
            memo = str(row.get("memo", "")).strip()
            targets.append({
                "code": code,
                "name": "" if name.lower() == "nan" else name,
                "memo": "" if memo.lower() == "nan" else memo,
            })
    return targets


def calc_moving_averages(close_series: pd.Series, windows: list[int]) -> dict[str, float | None]:
    result: dict[str, float | None] = {}
    for w in windows:
        col_name = f"ma{w}"
        if len(close_series) >= w:
            val = close_series.rolling(window=w).mean().iloc[-1]
            result[col_name] = round(float(val), 2) if pd.notna(val) else None
        else:
            result[col_name] = None
    return result


def main():
    targets = load_watchlist_from_sheet(SHEET_CSV_URL)
    if not targets:
        raise RuntimeError("스프레드시트에 활성화된(enabled=TRUE) 종목이 없습니다.")

    kst_now = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=9)))
    # 200거래일 확보를 위해 넉넉히 400일 전부터 조회
    start_date = (kst_now - datetime.timedelta(days=400)).strftime("%Y-%m-%d")
    rows = []

    for item in targets:
        code = item["code"]
        df_price = fdr.DataReader(code, start_date)
        if df_price is None or df_price.empty or "Close" not in df_price.columns:
            print(f"[{code}] 시세 조회 실패 또는 데이터 없음")
            continue

        df_price = df_price.dropna(subset=["Close"])
        if df_price.empty:
            print(f"[{code}] 유효한 종가 데이터 없음")
            continue

        close_series = df_price["Close"].astype(float)
        latest = df_price.iloc[-1]
        prev_close = float(close_series.iloc[-2]) if len(close_series) >= 2 else float(close_series.iloc[-1])
        close_price = float(close_series.iloc[-1])
        change_pct = round(((close_price - prev_close) / prev_close) * 100, 2) if prev_close else 0.0

        ma_values = calc_moving_averages(close_series, MA_WINDOWS)

        row_data = {
            "기준일자": latest.name.strftime("%Y-%m-%d"),
            "조회시각_KST": kst_now.strftime("%H:%M:%S"),
            "종목코드": code,
            "종목명": item["name"],
            "메모": item["memo"],
            "종가_현재가": int(close_price),
            "전일대비_pct": change_pct,
            "거래량": int(latest["Volume"]) if "Volume" in latest and pd.notna(latest["Volume"]) else 0,
        }
        row_data.update(ma_values)
        rows.append(row_data)

    if not rows:
        raise RuntimeError("수집된 시세 데이터가 없어 CSV 저장을 중단합니다.")

    result_df = pd.DataFrame(rows)
    result_df.to_csv("watchlist_result.csv", index=False, encoding="utf-8-sig")

    os.makedirs("history", exist_ok=True)
    history_path = os.path.join("history", f"watchlist_{kst_now.strftime('%Y%m%d')}.csv")
    result_df.to_csv(history_path, index=False, encoding="utf-8-sig")
    print(f"저장 완료: watchlist_result.csv, {history_path} ({len(rows)}종목)")


if __name__ == "__main__":
    main()
