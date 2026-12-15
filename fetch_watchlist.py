import datetime
import io
import os
import FinanceDataReader as fdr
import pandas as pd
import requests

DAILY_MA_WINDOWS = [5, 10, 20, 60, 112, 120, 200, 224, 448]

SOURCES = [
    {
        "key": "yeokmae",
        "label": "역매공파",
        "url": "https://docs.google.com/spreadsheets/d/e/2PACX-1vQdLIUDy6oBjk77ox_lPdAsZjijkXMiwX3hrwtc1WzC69OuQRxHbCfUoIJghuq6h5bRYA8cAknVIpzU/pub?output=csv",
        "latest_file": "yeokmae_result.csv",
        "history_prefix": "yeokmae",
    },
    {
        "key": "weekly",
        "label": "주봉투자",
        "url": "https://docs.google.com/spreadsheets/d/e/2PACX-1vQYTMk2uy5nKSbmGWePnMiXFrpjc3I2lmoaSo2u4xYiWhTs-Njs2sT7_jTLu7Hn1F6dVw8zbaucanDd/pub?output=csv",
        "latest_file": "weekly_result.csv",
        "history_prefix": "weekly",
    },
    {
        "key": "monthly",
        "label": "월봉투자",
        "url": "https://docs.google.com/spreadsheets/d/e/2PACX-1vS9ObFpYX7sDkQwYQ726FjIAYbXZkn1YXPgCsYoWXOZN9pTNGxMNF2i-pizoAtIZEhcLlUYfGROe6Gj/pub?output=csv",
        "latest_file": "monthly_result.csv",
        "history_prefix": "monthly",
    },
]


def load_watchlist_from_sheet(url: str, label: str) -> list[dict[str, str]]:
    if not url:
        print(f"[{label}] CSV URL이 비어 있어 건너뜁니다.")
        return []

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


def calc_daily_mas(close_series: pd.Series, windows: list[int]) -> dict[str, float | None]:
    result: dict[str, float | None] = {}
    for w in windows:
        col_name = f"ma{w}"
        if len(close_series) >= w:
            val = close_series.rolling(window=w).mean().iloc[-1]
            result[col_name] = round(float(val), 2) if pd.notna(val) else None
        else:
            result[col_name] = None
    return result


def calc_periodic_ma10(close_series: pd.Series, rule: str, col_name: str) -> dict[str, float | None]:
    if close_series.empty:
        return {col_name: None}

    s = close_series.copy()
    if not isinstance(s.index, pd.DatetimeIndex):
        s.index = pd.to_datetime(s.index)
    s = s.sort_index()

    daily_filled = s.ffill()
    period_close = daily_filled.resample(rule).last().dropna()

    if len(period_close) >= 10:
        val = period_close.rolling(window=10).mean().iloc[-1]
        return {col_name: round(float(val), 2) if pd.notna(val) else None}
    return {col_name: None}


def fetch_source_df(targets: list[dict[str, str]], start_date: str, kst_now: datetime.datetime, label: str) -> pd.DataFrame:
    rows = []
    for item in targets:
        code = item["code"]
        df_price = fdr.DataReader(code, start_date)
        if df_price is None or df_price.empty or "Close" not in df_price.columns:
            print(f"[{label}:{code}] 시세 조회 실패 또는 데이터 없음")
            continue

        df_price = df_price.dropna(subset=["Close"]).sort_index()
        if df_price.empty:
            print(f"[{label}:{code}] 유효한 종가 데이터 없음")
            continue

        close_series = df_price["Close"].astype(float)
        latest = df_price.iloc[-1]
        prev_close = float(close_series.iloc[-2]) if len(close_series) >= 2 else float(close_series.iloc[-1])
        close_price = float(close_series.iloc[-1])
        change_pct = round(((close_price - prev_close) / prev_close) * 100, 2) if prev_close else 0.0

        row_data: dict[str, object] = {
            "기준일자": latest.name.strftime("%Y-%m-%d"),
            "조회시각_KST": kst_now.strftime("%H:%M:%S"),
            "종목코드": code,
            "종목명": item["name"],
            "메모": item["memo"],
            "종가_현재가": int(close_price),
            "전일대비_pct": change_pct,
            "거래량": int(latest["Volume"]) if "Volume" in latest and pd.notna(latest["Volume"]) else 0,
        }
        row_data.update(calc_daily_mas(close_series, DAILY_MA_WINDOWS))
        row_data.update(calc_periodic_ma10(close_series, "W", "wma10"))
        row_data.update(calc_periodic_ma10(close_series, "ME", "mma10"))
        rows.append(row_data)

    return pd.DataFrame(rows)


def main():
    kst_now = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=9)))
    start_date = (kst_now - datetime.timedelta(days=1200)).strftime("%Y-%m-%d")
    os.makedirs("history", exist_ok=True)

    total_saved_sources = 0

    for src in SOURCES:
        label = src["label"]
        targets = load_watchlist_from_sheet(src["url"], label)
        if not targets:
            print(f"[{label}] 활성화된 종목이 없어 건너뜁니다.")
            continue

        result_df = fetch_source_df(targets, start_date, kst_now, label)
        if result_df.empty:
            print(f"[{label}] 수집된 시세 데이터가 없어 건너뜁니다.")
            continue

        latest_dates = sorted(result_df["기준일자"].dropna().unique().tolist())
        latest_path = src["latest_file"]
        history_path = os.path.join("history", f"{src['history_prefix']}_{kst_now.strftime('%Y%m%d')}.csv")

        result_df.to_csv(latest_path, index=False, encoding="utf-8-sig")
        result_df.to_csv(history_path, index=False, encoding="utf-8-sig")
        total_saved_sources += 1
        print(
            f"[{label}] 저장 완료: {latest_path}, {history_path} "
            f"({len(result_df)}종목, 데이터 기준일자={latest_dates}, 조회시각_KST={kst_now.strftime('%H:%M:%S')})"
        )

    if total_saved_sources == 0:
        raise RuntimeError("모든 소스에서 수집된 시세 데이터가 없어 CSV 저장을 중단합니다.")


if __name__ == "__main__":
    main()
