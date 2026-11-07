"""Tomorrow's respiratory ER visits: small, chronological Beijing 2013 pilot."""

import hashlib
import json
from pathlib import Path

import joblib
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import ExtraTreesRegressor
from sklearn.impute import SimpleImputer
from sklearn.linear_model import PoissonRegressor, Ridge
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, SplineTransformer, StandardScaler

from .config import project_root
from .ml_models import regression_metrics

SOURCE = "https://journals.plos.org/plosone/article?id=10.1371/journal.pone.0153099"
SHA256 = "96ffd0f1eabea2b1a258a4f8803d1d406c434b0bd94f0429b105a63236030eff"


def load_health(root):
    source = root / "data/raw/health/beijing_2013_plos/pone.0153099.s001.xls"
    if hashlib.sha256(source.read_bytes()).hexdigest() != SHA256:
        raise ValueError("Source XLS changed; check provenance.")
    raw = pd.read_excel(source, header=None, sheet_name="Sheet1", engine="xlrd")
    data = raw.iloc[3:].copy()
    data.columns = ["date"] + raw.iloc[2, 1:].tolist()
    data["date"] = pd.to_datetime(data.date)
    for c in data.columns[1:]:
        data[c] = pd.to_numeric(data[c].astype(str).str.strip(), errors="coerce")
    data = data.sort_values("date").reset_index(drop=True)
    if (
        len(data) != 365
        or data.date.duplicated().any()
        or not data.date.diff().dropna().eq(pd.Timedelta(days=1)).all()
    ):
        raise ValueError("Expected complete daily calendar for 2013.")
    if (
        data.Total.isna().any()
        or data.Total.lt(0).any()
        or data.Total.mod(1).ne(0).any()
    ):
        raise ValueError("Invalid ER counts.")
    return data


def make_features(data):
    f = pd.DataFrame({"origin": data.date, "date": data.date + pd.Timedelta(days=1)})
    for lag in (0, 1, 2, 3):
        f[f"pm_lag{lag}"] = data["PM2.5"].shift(lag)
    f["pm_mean3"] = data["PM2.5"].rolling(3).mean()
    f["pm_mean7"] = data["PM2.5"].rolling(7).mean()
    f["pm_missing"] = data["PM2.5"].isna().astype(int)
    f["temperature"], f["humidity"] = data.Temperature, data["Relative humidity"]
    # Assume visits are reported one day late; counts on origin day cannot enter X.
    for lag in (1, 2, 6, 7, 8, 13, 14):
        f[f"visits_lag{lag}"] = data.Total.shift(lag)
    for window in (7, 28):
        f[f"visits_mean{window}"] = data.Total.shift(1).rolling(window).mean()
    f["weekly_change"] = f.visits_lag1 - f.visits_lag8
    f["target_dow"] = f.date.dt.dayofweek
    f["annual_sin"] = np.sin(2 * np.pi * f.date.dt.dayofyear / 365.25)
    f["annual_cos"] = np.cos(2 * np.pi * f.date.dt.dayofyear / 365.25)
    f["weekday_mean"] = [
        data.loc[(data.date < origin) & data.date.dt.dayofweek.eq(dow), "Total"]
        .tail(4)
        .mean()
        for origin, dow in zip(f.origin, f.target_dow)
    ]
    f["actual"] = data.Total.shift(-1)
    return f.loc[f.visits_mean28.notna()].reset_index(drop=True)


def feature_groups():
    calendar = ["target_dow", "annual_sin", "annual_cos"]
    history = [f"visits_lag{i}" for i in (1, 2, 6, 7, 8, 13, 14)] + [
        "visits_mean7",
        "visits_mean28",
        "weekly_change",
    ]
    weather = ["temperature", "humidity"]
    pm = [f"pm_lag{i}" for i in (0, 1, 2, 3)] + ["pm_mean3", "pm_mean7", "pm_missing"]
    return {
        "history_weather": history + weather + calendar,
        "history_weather_PM": history + weather + pm + calendar,
        "weather_PM_only": weather + pm + calendar,
    }


def model_pipeline(columns, kind, parameter):
    smooth = [
        c
        for c in columns
        if c.startswith("pm_") and c != "pm_missing" or c in ("temperature", "humidity")
    ]
    numeric = [c for c in columns if c != "target_dow"]
    weekday = (
        "weekday",
        OneHotEncoder(
            categories=[list(range(7))], handle_unknown="ignore", sparse_output=False
        ),
        ["target_dow"],
    )
    if kind == "GAM":
        linear = [c for c in numeric if c not in smooth]
        prepare = ColumnTransformer(
            [
                (
                    "smooth",
                    Pipeline(
                        [
                            (
                                "missing",
                                SimpleImputer(
                                    strategy="median", keep_empty_features=True
                                ),
                            ),
                            (
                                "spline",
                                SplineTransformer(
                                    n_knots=4,
                                    degree=2,
                                    knots="uniform",
                                    include_bias=False,
                                    extrapolation="constant",
                                ),
                            ),
                            ("scale", StandardScaler()),
                        ]
                    ),
                    smooth,
                ),
                (
                    "linear",
                    Pipeline(
                        [
                            (
                                "missing",
                                SimpleImputer(
                                    strategy="median", keep_empty_features=True
                                ),
                            ),
                            ("scale", StandardScaler()),
                        ]
                    ),
                    linear,
                ),
                weekday,
            ]
        )
        model = PoissonRegressor(alpha=parameter, max_iter=2000, tol=1e-7)
    else:
        prepare = ColumnTransformer(
            [
                (
                    "numeric",
                    Pipeline(
                        [
                            (
                                "missing",
                                SimpleImputer(
                                    strategy="median", keep_empty_features=True
                                ),
                            ),
                            ("scale", StandardScaler()),
                        ]
                    ),
                    numeric,
                ),
                weekday,
            ]
        )
        model = (
            Ridge(alpha=parameter)
            if kind == "Ridge"
            else ExtraTreesRegressor(
                n_estimators=80,
                max_depth=8,
                min_samples_leaf=int(parameter),
                random_state=42,
                n_jobs=2,
            )
        )
    return Pipeline([("prepare", prepare), ("model", model)])


def _baseline(name, frame):
    return frame[
        {
            "LastAvailable": "visits_lag1",
            "Recent7Mean": "visits_mean7",
            "WeekdayMean": "weekday_mean",
        }[name]
    ].to_numpy()


def _predict(model, columns, frame):
    return np.maximum(0, model.predict(frame[columns]))


def run_health_forecast(root=None):
    from threadpoolctl import threadpool_limits

    root = project_root(root)
    output = root / "outputs/health_forecast"
    for folder in ("tables", "figures", "models"):
        (output / folder).mkdir(parents=True, exist_ok=True)
    data = load_health(root)
    frame = make_features(data)
    groups = feature_groups()
    baseline_names = ("LastAvailable", "Recent7Mean", "WeekdayMean")
    candidates = {
        f"{kind}_{group}_{value:g}": (kind, group, value)
        for group in groups
        for kind, values in [
            ("Ridge", (1.0, 100.0)),
            ("GAM", (1.0, 10.0)),
            ("ExtraTrees", (3.0, 10.0)),
        ]
        for value in values
    }
    tuning = []
    fold_predictions = []
    split_audit = []
    # Repeated chronological validation; parameters never selected using final test.
    with threadpool_limits(limits=1):
        for month in range(4, 9):
            start = pd.Timestamp(2013, month, 1)
            end = start + pd.offsets.MonthEnd(0)
            if month == 8:
                end = pd.Timestamp("2013-08-30")
            train = frame.loc[
                frame.date.le(start - pd.Timedelta(days=2)) & frame.actual.notna()
            ]
            valid = frame.loc[frame.date.between(start, end) & frame.actual.notna()]
            split_audit.append(
                {
                    "fold": f"validation_{month:02}",
                    "train_n": len(train),
                    "train_label_end": train.date.max(),
                    "origin_first": valid.origin.min(),
                    "label_start": valid.date.min(),
                    "label_end": valid.date.max(),
                }
            )
            if train.date.max() > valid.origin.min() - pd.Timedelta(days=1):
                raise ValueError("Training labels not available at forecast origin.")
            for name, spec in [
                *candidates.items(),
                *((n, None) for n in baseline_names),
            ]:
                if spec:
                    kind, group, value = spec
                    columns = groups[group]
                    fitted = model_pipeline(columns, kind, value).fit(
                        train[columns], train.actual
                    )
                    pred = _predict(fitted, columns, valid)
                else:
                    pred = _baseline(name, valid)
                tuning.append(
                    {
                        "candidate": name,
                        "month": month,
                        **regression_metrics(valid.actual, pred),
                    }
                )
                fold_predictions.append(
                    pd.DataFrame(
                        {
                            "candidate": name,
                            "date": valid.date,
                            "actual": valid.actual,
                            "predicted": pred,
                        }
                    )
                )
            print(
                f"Validation month {month}: {len(train)} training days, {len(valid)} validation days",
                flush=True,
            )
        validation = pd.DataFrame(tuning)
        all_val = pd.concat(fold_predictions, ignore_index=True)
        ranking = (
            pd.DataFrame(
                [
                    {
                        "candidate": name,
                        **regression_metrics(part.actual, part.predicted),
                    }
                    for name, part in all_val.groupby("candidate")
                ]
            )
            .sort_values("MAE")
            .reset_index(drop=True)
        )
        winner = ranking.iloc[0].candidate
        # Retain the best setting per family/group for an honest final comparison.
        finalists = list(baseline_names)
        for kind in ("Ridge", "GAM", "ExtraTrees"):
            for group in groups:
                ids = [
                    n for n, (k, g, _) in candidates.items() if k == kind and g == group
                ]
                finalists.append(
                    ranking.loc[ranking.candidate.isin(ids)].iloc[0].candidate
                )
        train = frame.loc[frame.date.le("2013-08-30") & frame.actual.notna()]
        calibration = frame.loc[frame.date.between("2013-09-01", "2013-09-29")]
        test = frame.loc[frame.date.between("2013-10-01", "2013-12-31")]
        latest = frame.tail(1)
        score_rows = []
        pred_rows = []
        latest_rows = []
        widths = {}
        for name in finalists:
            if name in candidates:
                kind, group, value = candidates[name]
                columns = groups[group]
                fitted = model_pipeline(columns, kind, value).fit(
                    train[columns], train.actual
                )
                cp = _predict(fitted, columns, calibration)
                tp = _predict(fitted, columns, test)
                lp = _predict(fitted, columns, latest)
                if name == winner:
                    joblib.dump(
                        {"model": fitted, "columns": columns, "candidate": name},
                        output / "models/tomorrow.joblib",
                        compress=3,
                    )
            else:
                cp, tp, lp = (
                    _baseline(name, part) for part in (calibration, test, latest)
                )
            errors = np.abs(cp - calibration.actual.to_numpy())
            width = float(
                np.sort(errors)[
                    min(len(errors), int(np.ceil(0.9 * (len(errors) + 1)))) - 1
                ]
            )
            widths[name] = width
            low = np.maximum(0, tp - width)
            high = tp + width
            reference = test.visits_mean28.to_numpy()
            predicted_rise = tp >= 1.1 * reference
            actual_rise = test.actual.to_numpy() >= 1.1 * reference
            true_positive = int((predicted_rise & actual_rise).sum())
            score_rows.append(
                {
                    "candidate": name,
                    "selected_on_validation": name == winner,
                    **regression_metrics(test.actual, tp),
                    "error_band_coverage": float(
                        ((test.actual >= low) & (test.actual <= high)).mean()
                    ),
                    "flagged_days": int(predicted_rise.sum()),
                    "actual_rise_days": int(actual_rise.sum()),
                    "increase_precision": (
                        true_positive / int(predicted_rise.sum())
                        if predicted_rise.any()
                        else np.nan
                    ),
                    "increase_recall": (
                        true_positive / int(actual_rise.sum())
                        if actual_rise.any()
                        else np.nan
                    ),
                }
            )
            pred_rows.append(
                pd.DataFrame(
                    {
                        "candidate": name,
                        "origin": test.origin,
                        "date": test.date,
                        "actual": test.actual,
                        "predicted": tp,
                        "reference_28days": reference,
                        "low": low,
                        "high": high,
                        "estimated_increase": predicted_rise,
                    }
                )
            )
            reference = float(latest.visits_mean28.iloc[0])
            threshold = reference * 1.1
            latest_rows.append(
                {
                    "candidate": name,
                    "selected_on_validation": name == winner,
                    "origin": latest.origin.iloc[0],
                    "forecast_date": latest.date.iloc[0],
                    "predicted_visits": float(lp[0]),
                    "reference_28days": reference,
                    "low": max(0, float(lp[0]) - width),
                    "high": float(lp[0]) + width,
                    "estimated_increase": bool(lp[0] >= threshold),
                    "already_elevated": bool(latest.visits_lag1.iloc[0] >= threshold),
                }
            )
    metrics = pd.DataFrame(score_rows)
    predictions = pd.concat(pred_rows, ignore_index=True)
    latest_table = pd.DataFrame(latest_rows)
    tables = {
        "validation": ranking,
        "validation_by_month": validation,
        "test_metrics": metrics,
        "test_predictions": predictions,
        "latest_forecast": latest_table,
        "split_audit": pd.DataFrame(split_audit),
    }
    for name, table in tables.items():
        table.to_csv(output / "tables" / f"{name}.csv", index=False)
    config = {
        "source": SOURCE,
        "sha256": SHA256,
        "endpoint": "Respiratory emergency room visits, 10 urban Beijing hospitals; not incident disease",
        "horizon_days": 1,
        "assumptions": "Origin is end of day; PM/weather through origin, ER count through origin minus one day",
        "validation": "Expanding training / monthly validation Apr–Aug 2013; pooled validation MAE selects candidates",
        "frozen_training_labels_end": "2013-08-30",
        "calibration": "September 1–29 labels, available by end September 30 with one-day reporting delay",
        "test": "October–December 2013",
        "selected_candidate": winner,
        "features": groups,
        "rise_threshold": "110% of previous 28-day mean, exploratory not clinical",
        "uncertainty": "90% historical absolute-error band from September; no coverage guarantee under drift",
        "status": "Exploratory reanalysis of an already examined dataset; not an independent confirmatory test or live health warning",
    }
    (output / "run_config.json").write_text(
        json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    view = predictions.loc[predictions.candidate.eq(winner)]
    fig, axes = plt.subplots(1, 2, figsize=(14, 4))
    metrics.sort_values("MAE").plot.barh(
        x="candidate", y="MAE", ax=axes[0], legend=False
    )
    axes[0].set(
        title="Test MAE (selection was on Apr–Aug validation)", xlabel="ER visits"
    )
    axes[1].plot(view.date, view.actual, label="Observed", lw=1)
    axes[1].plot(view.date, view.predicted, label="Forecast", lw=1)
    axes[1].fill_between(
        view.date, view.low, view.high, alpha=0.15, label="Historical error band"
    )
    axes[1].set(title=f"Tomorrow forecast: {winner}", ylabel="Respiratory ER visits")
    axes[1].legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(output / "figures/tomorrow_forecast.png", dpi=160)
    plt.close(fig)
    write_summary(output, tables, config)
    return {**tables, "selected_candidate": winner, "output": output}


def write_summary(output, tables, config):
    def md(frame, columns):
        rows = [
            "| " + " | ".join(columns) + " |",
            "| " + " | ".join(["---"] * len(columns)) + " |",
        ]
        for _, row in frame[columns].iterrows():
            rows.append(
                "| "
                + " | ".join(
                    f"{v:.2f}" if isinstance(v, (float, np.floating)) else str(v)
                    for v in row
                )
                + " |"
            )
        return "\n".join(rows)

    winner = config["selected_candidate"]
    metrics = tables["test_metrics"]
    latest = tables["latest_forecast"]
    chosen = latest.loc[latest.selected_on_validation].iloc[0]
    result = (
        "ước tính cao hơn mức nền"
        if chosen.estimated_increase
        else "chưa ước tính tăng vượt mức nền"
    )
    body = f"""# Dự báo lượt cấp cứu ngày mai — bản gọn

## Mục tiêu
Dùng bụi, thời tiết và lịch sử cấp cứu đã biết để thử dự báo số lượt cấp cứu hô hấp ngày mai.
So sánh có/không có bụi để kiểm tra giá trị thêm; không ép GAM phải là model tốt nhất.
Không gọi ngày dự báo là độ trễ sinh học hoặc kết luận bụi gây ra mức tăng.

## Đã chạy
- Dữ liệu thật 365 ngày năm 2013, 92.464 lượt cấp cứu từ 10 bệnh viện nội thành Bắc Kinh.
- 18 cấu hình Ridge/GAM/ExtraTrees trên 3 bộ đầu vào, cộng 3 baseline.
- Chọn bằng MAE gộp của các tháng validation 4–8, mỗi tháng chỉ học từ quá khứ.
- Chọn model bằng nhãn validation đến 30/8; refit bằng nhãn đến 30/8.
  Dải sai số dùng nhãn 1–29/9 để không nhìn trước số ca 30/9 khi dự báo cho 1/10; tháng 10–12 kiểm tra.
- Giả định bụi/thời tiết có cuối ngày và số lượt cấp cứu có chậm một ngày; chưa xác minh độ trễ báo cáo vận hành.

## Kết quả
Model chọn bằng validation: **{winner}**. Không đổi lựa chọn bằng kết quả test.

{md(metrics,['candidate','selected_on_validation','MAE','RMSE','R2','error_band_coverage','increase_precision','increase_recall'])}

Các hàng weather_PM_only không dùng lịch sử cấp cứu. Các hàng history_weather_PM và history_weather
cho phép so sánh giá trị thêm của PM; không mặc định PM hoặc mô hình phức tạp sẽ cải thiện.

## Ví dụ dự báo từ cuối {chosen.origin.date()}
Dự báo cho **{chosen.forecast_date.date()}**: khoảng **{chosen.predicted_visits:.0f} lượt**,
dải sai số lịch sử tham khảo **{chosen.low:.0f}–{chosen.high:.0f}**; mức nền 28 ngày là **{chosen.reference_28days:.0f} lượt**.
Kết luận điểm: **{result}** (ngưỡng thử nghiệm +10%, không phải ngưỡng y tế).
Số lượt gần nhất đã cao hơn nền: **{chosen.already_elevated}**. Nếu đã cao thì không coi ngày mai là ngày bắt đầu tăng.
Đây là ví dụ lịch sử 2013/2014, không phải cảnh báo cho hôm nay.

## Giới hạn và bước tiếp
Một năm dữ liệu không đại diện nhiều mùa/năm và chưa kiểm chứng ở thành phố khác.
Test đã được xem ở thử nghiệm trước; đây là phân tích thăm dò, cần dữ liệu độc lập để xác nhận.
Chưa có xác suất cảnh báo được hiệu chuẩn; dải lỗi tháng 9 có thể thiếu coverage khi phân phối đổi.
Nếu model chưa tốt hơn baseline thì phải báo đúng, không xóa kết quả hoặc chọn lại bằng test.
Sau khi ngày mai đủ ổn trên dữ liệu độc lập mới mở rộng 2–5 ngày; chưa nối với PM dự báo.

Nguồn: [Xu et al. (2016), S1 Database]({SOURCE}). Giữ ghi công CC BY.
Chạy: `python scripts/run_son_notebooks.py 10`.
"""
    (output / "KET_QUA.md").write_text(body, encoding="utf-8")
