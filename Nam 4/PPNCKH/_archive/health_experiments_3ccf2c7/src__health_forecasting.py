"""Direct 1–5 day forecasting of real respiratory ER visits, Beijing 2013.

An exploratory retrospective benchmark, not an individual health alert system.
Daily PM/weather are assumed available after origin-day close; ER counts through
origin minus one day are assumed available. No future observed exposures enter X.
"""

import hashlib
import json
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.impute import SimpleImputer
from sklearn.linear_model import PoissonRegressor
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, SplineTransformer, StandardScaler

from .config import project_root
from .ml_models import regression_metrics

SOURCE_URL = "https://journals.plos.org/plosone/article?id=10.1371/journal.pone.0153099"
DOWNLOAD_URL = "https://journals.plos.org/plosone/article/file?id=10.1371/journal.pone.0153099.s001&type=supplementary"
SOURCE_SHA256 = "96ffd0f1eabea2b1a258a4f8803d1d406c434b0bd94f0429b105a63236030eff"
HORIZONS = (1, 2, 3, 4, 5)


def load_real_health(root):
    path = root / "data/raw/health/beijing_2013_plos/pone.0153099.s001.xls"
    if hashlib.sha256(path.read_bytes()).hexdigest() != SOURCE_SHA256:
        raise ValueError("Source file changed; review provenance before running.")
    raw = pd.read_excel(path, header=None, sheet_name="Sheet1", engine="xlrd")
    frame = raw.iloc[3:].copy()
    frame.columns = ["date"] + raw.iloc[2, 1:].tolist()
    frame["date"] = pd.to_datetime(frame.date)
    for column in frame.columns[1:]:
        frame[column] = pd.to_numeric(
            frame[column].astype(str).str.strip(), errors="coerce"
        )
    frame = frame.sort_values("date").reset_index(drop=True)
    if (
        len(frame) != 365
        or frame.date.duplicated().any()
        or not frame.date.diff().dropna().eq(pd.Timedelta(days=1)).all()
    ):
        raise ValueError("Expected 365 unique consecutive daily observations in 2013.")
    if (
        frame.Total.isna().any()
        or frame.Total.lt(0).any()
        or frame.Total.mod(1).ne(0).any()
    ):
        raise ValueError("Missing or invalid respiratory ER counts.")
    return frame


def make_health_features(frame, horizon):
    """No value after origin is used except target labels for retrospective scoring."""
    if horizon not in HORIZONS:
        raise ValueError("Horizon must be 1–5 days.")
    f = pd.DataFrame(
        {"origin": frame.date, "target_date": frame.date + pd.Timedelta(days=horizon)}
    )
    for lag in (0, 1, 2, 3, 5):
        f[f"pm_lag{lag}"] = frame["PM2.5"].shift(lag)
    for window in (3, 7):
        f[f"pm_mean{window}"] = frame["PM2.5"].rolling(window).mean()
    f["pm_missing"] = frame["PM2.5"].isna().astype(int)
    f["temperature"] = frame.Temperature
    f["humidity"] = frame["Relative humidity"]
    # One-day reporting delay for health outcomes. Calendar target weekday is known.
    known = frame.Total.shift(1)
    f["visits_lag1"] = known
    f["visits_lag7"] = frame.Total.shift(7)
    f["visits_mean7"] = known.rolling(7).mean()
    f["visits_mean28"] = known.rolling(28).mean()
    f["target_dow"] = f.target_date.dt.dayofweek
    f["annual_sin"] = np.sin(2 * np.pi * f.target_date.dt.dayofyear / 365.25)
    f["annual_cos"] = np.cos(2 * np.pi * f.target_date.dt.dayofyear / 365.25)
    f["target"] = frame.Total.shift(-horizon)
    # Baseline same weekday, last 8 eligible occurrences, never including origin.
    f["weekday_baseline"] = [
        frame.loc[(frame.date < date) & (frame.date.dt.dayofweek == dow), "Total"]
        .tail(8)
        .mean()
        for date, dow in zip(f.origin, f.target_dow)
    ]
    return f


def calendar_split(f, split):
    bounds = {
        "train": ("2013-01-29", "2013-06-30"),
        "validation": ("2013-07-01", "2013-08-31"),
        "calibration": ("2013-09-01", "2013-09-30"),
        "test": ("2013-10-01", "2013-12-31"),
    }
    start, end = map(pd.Timestamp, bounds[split])
    # Common origins for all horizons; no target crosses any period boundary.
    mask = (
        f.origin.ge(start)
        & f.origin.le(end - pd.Timedelta(days=max(HORIZONS)))
        & f.target_date.le(end)
    )
    mask &= f.target.notna() & f.visits_mean28.notna() & f.weekday_baseline.notna()
    return f.loc[mask].copy()


def make_count_gam(columns, knots, alpha):
    linear = [c for c in columns if c in ("pm_missing", "annual_sin", "annual_cos")]
    numeric = [c for c in columns if c != "target_dow" and c not in linear]
    prepare = ColumnTransformer(
        [
            (
                "smooth",
                Pipeline(
                    [
                        (
                            "missing",
                            SimpleImputer(strategy="median", keep_empty_features=True),
                        ),
                        (
                            "spline",
                            SplineTransformer(
                                n_knots=knots,
                                degree=2,
                                knots="quantile",
                                include_bias=False,
                                extrapolation="constant",
                            ),
                        ),
                        ("scale", StandardScaler()),
                    ]
                ),
                numeric,
            ),
            ("linear", StandardScaler(), linear),
            (
                "weekday",
                OneHotEncoder(
                    categories=[list(range(7))],
                    handle_unknown="ignore",
                    sparse_output=False,
                ),
                ["target_dow"],
            ),
        ]
    )
    return Pipeline(
        [
            ("prepare", prepare),
            ("count", PoissonRegressor(alpha=alpha, max_iter=2000, tol=1e-7)),
        ]
    )


def forecast_rise_table(predictions, reference, half_width, rise_fraction=0.10):
    reference = np.asarray(reference, dtype=float)
    if not np.isfinite(reference).all() or (reference <= 0).any() or half_width < 0:
        raise ValueError("Invalid reference level/error width.")
    pred = np.asarray(predictions, dtype=float)
    if not np.isfinite(pred).all() or (pred < 0).any():
        raise ValueError("Invalid predicted counts.")
    lower = np.maximum(0, pred - half_width)
    upper = pred + half_width
    threshold = reference * (1 + rise_fraction)
    return pd.DataFrame(
        {
            "predicted_visits": pred,
            "recent28day_reference": reference,
            "increase_threshold": threshold,
            "change_pct": 100 * (pred / reference - 1),
            "error_band_low": lower,
            "error_band_high": upper,
            "estimated_increase": pred >= threshold,
            "clear_increase_over_error_band": lower > threshold,
        }
    )


def run_health_forecasting(root=None):
    import joblib
    from threadpoolctl import threadpool_limits

    root = project_root(root)
    output = root / "outputs/health_forecast_real"
    dirs = {
        name: output / name
        for name in ("tables", "figures", "models", "predictions", "reports")
    }
    for folder in dirs.values():
        folder.mkdir(parents=True, exist_ok=True)
    raw = load_real_health(root)
    pm = [f"pm_lag{i}" for i in (0, 1, 2, 3, 5)] + [
        "pm_mean3",
        "pm_mean7",
        "pm_missing",
    ]
    weather = ["temperature", "humidity", "annual_sin", "annual_cos", "target_dow"]
    visits = ["visits_lag1", "visits_lag7", "visits_mean7", "visits_mean28"]
    feature_sets = {
        "GAM_exposure_only": pm + weather,
        "GAM_history_no_PM": weather + visits,
        "GAM_PM_and_history": pm + weather + visits,
    }
    metrics = []
    search = []
    choices = []
    predictions = []
    split_rows = []
    examples = []
    examples_all = []
    # A fixed historical origin with all five future outcomes present, never used for selection.
    example_origin = pd.Timestamp("2013-12-26")
    with threadpool_limits(limits=1):
        for horizon in HORIZONS:
            frame = make_health_features(raw, horizon)
            parts = {
                s: calendar_split(frame, s)
                for s in ("train", "validation", "calibration", "test")
            }
            for split, part in parts.items():
                if part.empty:
                    raise ValueError(f"Empty {split} at horizon {horizon}")
                split_rows.append(
                    {
                        "horizon_days": horizon,
                        "split": split,
                        "n": len(part),
                        "origin_start": part.origin.min(),
                        "origin_end": part.origin.max(),
                        "label_start": part.target_date.min(),
                        "label_end": part.target_date.max(),
                    }
                )
            assert parts["train"].target_date.max() < parts["validation"].origin.min()
            assert (
                parts["validation"].target_date.max()
                < parts["calibration"].origin.min()
            )
            assert parts["calibration"].target_date.max() < parts["test"].origin.min()
            train, validation = parts["train"], parts["validation"]
            refit = pd.concat([train, validation], ignore_index=True)
            models = {}
            selection_candidates = []
            baseline_functions = {
                "LastAvailableCount": lambda d: d.visits_lag1.to_numpy(),
                "Recent28DayMean": lambda d: d.visits_mean28.to_numpy(),
                "RecentWeekdayMean": lambda d: d.weekday_baseline.to_numpy(),
            }
            for model, columns in feature_sets.items():
                candidates = []
                for knots in (3, 4):
                    for alpha in (0.1, 1.0, 10.0):
                        fitted = make_count_gam(columns, knots, alpha).fit(
                            train[columns], train.target
                        )
                        score = regression_metrics(
                            validation.target, fitted.predict(validation[columns])
                        )
                        row = {
                            "horizon_days": horizon,
                            "model": model,
                            "knots": knots,
                            "alpha": alpha,
                            **score,
                        }
                        candidates.append(row)
                        search.append(row)
                best = min(candidates, key=lambda r: r["MAE"])
                models[model] = make_count_gam(
                    columns, best["knots"], best["alpha"]
                ).fit(refit[columns], refit.target)
                joblib.dump(
                    models[model],
                    dirs["models"] / f"{model}_h{horizon}.joblib",
                    compress=3,
                )
                selection_candidates.append(
                    {"model": model, "validation_MAE": best["MAE"]}
                )
            for model, predict in baseline_functions.items():
                selection_candidates.append(
                    {
                        "model": model,
                        "validation_MAE": regression_metrics(
                            validation.target, predict(validation)
                        )["MAE"],
                    }
                )
            winner = min(selection_candidates, key=lambda r: r["validation_MAE"])[
                "model"
            ]
            choices.append(
                {
                    "horizon_days": horizon,
                    "selected_model": winner,
                    "selection": "July–August validation MAE",
                }
            )
            for model in [*feature_sets, *baseline_functions]:

                def predict(part):
                    return (
                        models[model].predict(part[feature_sets[model]])
                        if model in models
                        else baseline_functions[model](part)
                    )

                cal = parts["calibration"]
                calpred = predict(cal)
                errors = np.abs(cal.target.to_numpy() - calpred)
                # Independent September empirical errors, not a guaranteed medical probability interval.
                rank = min(len(errors), int(np.ceil((len(errors) + 1) * 0.9)))
                q = float(np.sort(errors)[rank - 1])
                for split in ("calibration", "test"):
                    part = parts[split]
                    pred = predict(part)
                    table = (
                        part[["origin", "target_date", "target"]]
                        .copy()
                        .reset_index(drop=True)
                    )
                    band = forecast_rise_table(pred, part.visits_mean28.to_numpy(), q)
                    band["latest_available_visits"] = part.visits_lag1.to_numpy()
                    band["already_above_threshold"] = (
                        band.latest_available_visits >= band.increase_threshold
                    )
                    table = pd.concat([table, band], axis=1)
                    table["horizon_days"] = horizon
                    table["model"] = model
                    table["split"] = split
                    table["actual_increase"] = table.target >= table.increase_threshold
                    tp = int((table.estimated_increase & table.actual_increase).sum())
                    fp = int((table.estimated_increase & ~table.actual_increase).sum())
                    fn = int((~table.estimated_increase & table.actual_increase).sum())
                    metrics.append(
                        {
                            "horizon_days": horizon,
                            "model": model,
                            "split": split,
                            **regression_metrics(part.target, pred),
                            "bias": float(np.mean(pred - part.target.to_numpy())),
                            "error_band_coverage": float(
                                (
                                    (table.target >= table.error_band_low)
                                    & (table.target <= table.error_band_high)
                                ).mean()
                            ),
                            "increase_precision": tp / (tp + fp) if tp + fp else np.nan,
                            "increase_recall": tp / (tp + fn) if tp + fn else np.nan,
                            "flagged_days": int(table.estimated_increase.sum()),
                            "actual_increase_days": int(table.actual_increase.sum()),
                        }
                    )
                    predictions.append(table)
                    if split == "test":
                        row = table.loc[table.origin.eq(example_origin)].copy()
                        row["selected_on_validation"] = model == winner
                        examples_all.append(row)
                        if model == winner:
                            examples.append(row)
            print(
                f"Real ER forecast: horizon {horizon} days; selected {winner} on validation",
                flush=True,
            )
    tables = {
        "metrics": pd.DataFrame(metrics),
        "tuning_validation": pd.DataFrame(search),
        "selected_models": pd.DataFrame(choices),
        "split_audit": pd.DataFrame(split_rows),
        "example_forecast": pd.concat(examples, ignore_index=True),
        "example_all_models": pd.concat(examples_all, ignore_index=True),
    }
    for name, table in tables.items():
        table.to_csv(dirs["tables"] / f"{name}.csv", index=False)
    combined = pd.concat(predictions, ignore_index=True)
    combined.to_csv(dirs["predictions"] / "rolling_origin_forecasts.csv", index=False)
    config = {
        "source": SOURCE_URL,
        "download": DOWNLOAD_URL,
        "source_sha256": SOURCE_SHA256,
        "endpoint": "Respiratory ER visits, 10 urban Beijing hospitals, not incident disease or all-city cases",
        "horizons_days": HORIZONS,
        "current_day_PM_weather_available": "after end of origin day; historical availability assumption, not validated operational latency",
        "latest_available_health_count": "origin minus 1 day; assumed reporting delay",
        "train": "Jan29–Jun30 labels",
        "tuning": "Jul–Aug labels",
        "calibration": "Sep labels",
        "test": "Oct–Dec labels",
        "refit": "train + validation, frozen before September",
        "no_future_inputs": True,
        "rise_definition": "predicted visits >= 110% of previous 28-day mean (through origin-1); exploratory operational threshold, not a clinical cutoff",
        "interval": "September empirical absolute errors, nominal 90%; time dependence/drift means no guaranteed coverage",
        "model": "L2-penalized additive B-spline Poisson regression, not a reproduction of the original paper GAM",
        "limits": "One year; no external-city validation; test already seen in previous work; added benchmark is exploratory. Increase is not proof that PM caused it.",
    }
    (output / "run_config.json").write_text(
        json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    fig, axes = plt.subplots(1, 2, figsize=(14, 4))
    scores = tables["metrics"].query('split == "test"')
    for model, part in scores.groupby("model"):
        axes[0].plot(part.horizon_days, part.MAE, marker="o", label=model)
    axes[0].set(
        xlabel="Days ahead",
        ylabel="MAE (ER visits)",
        title="Held-out October–December 2013",
    )
    axes[0].legend(fontsize=7)
    example = tables["example_forecast"]
    axes[1].errorbar(
        example.horizon_days,
        example.predicted_visits,
        yerr=[
            example.predicted_visits - example.error_band_low,
            example.error_band_high - example.predicted_visits,
        ],
        fmt="o-",
        capsize=4,
        label="Forecast ± historical error band",
    )
    axes[1].plot(example.horizon_days, example.target, "x--", label="Later observed")
    axes[1].axhline(
        example.increase_threshold.iloc[0], ls=":", label="Exploratory +10% threshold"
    )
    axes[1].set(
        xlabel="Days after 2013-12-26",
        ylabel="Respiratory ER visits",
        title="Historical example — no live health warning",
    )
    axes[1].legend(fontsize=7)
    fig.tight_layout()
    fig.savefig(dirs["figures"] / "real_health_forecasting.png", dpi=170)
    plt.close(fig)
    write_forecast_report(output, tables, config)
    return {**tables, "output": output}


def write_forecast_report(output, tables, config):
    def md(frame, columns):
        rows = [
            "| " + " | ".join(columns) + " |",
            "| " + " | ".join(["---"] * len(columns)) + " |",
        ]
        for _, r in frame[columns].iterrows():
            rows.append(
                "| "
                + " | ".join(
                    f"{v:.2f}" if isinstance(v, (float, np.floating)) else str(v)
                    for v in r
                )
                + " |"
            )
        return "\n".join(rows)

    selected = tables["selected_models"]
    test = tables["metrics"].query('split == "test"')
    selected_scores = test.merge(
        selected[["horizon_days", "selected_model"]],
        left_on=["horizon_days", "model"],
        right_on=["horizon_days", "selected_model"],
    )
    example = tables["example_forecast"]
    flag = example.loc[example.estimated_increase]
    first = (
        f"Dự báo vượt mức nền từ horizon +{int(flag.horizon_days.min())} ngày; không phải thời điểm khởi phát bệnh."
        if len(flag)
        else "Không có ngày nào vượt ngưỡng tăng theo ước lượng điểm trong 1–5 ngày."
    )
    clear = example.loc[example.clear_increase_over_error_band]
    clear_text = (
        f"Có {len(clear)} ngày vượt ngưỡng ngay cả ở cận dưới của dải sai số tham khảo."
        if len(clear)
        else "Chưa có ngày tăng rõ khi xét dải sai số tham khảo."
    )
    if example.already_above_threshold.any():
        first += " Số lượt cấp cứu gần nhất đã vượt mức nền, nên ví dụ này không xác định được ngày bắt đầu tăng."
    gam_example = tables["example_all_models"].query('model == "GAM_PM_and_history"')
    choice_description = "; ".join(
        f"+{r.horizon_days} ngày: {r.selected_model}" for r in selected.itertuples()
    )
    text = f"""# Thử dự báo lượt cấp cứu hô hấp thật — Bắc Kinh 2013

## Hiểu đơn giản
Mỗi cuối ngày, dùng bụi/thời tiết đã biết và lịch sử lượt cấp cứu được giả định đã báo cáo đến hôm qua,
để dự báo số lượt cấp cứu sau 1–5 ngày. Mỗi horizon có một mô hình riêng; không cộng một lag cố định.
Mô hình có thể dự báo xu hướng tăng, nhưng không chứng minh bụi gây ra mức tăng đó.

## Dữ liệu và đánh giá
- 365 ngày, 92.464 lượt cấp cứu hô hấp từ 10 bệnh viện nội thành; không phải số người mới mắc bệnh.
- Dùng bụi/thời tiết đi kèm bộ PLOS, không trộn với trạm UCI. PM2.5 thiếu 26 ngày; median chỉ học từ train.
- Train đến tháng 6; chọn tham số/model bằng tháng 7–8; refit train+validation;
  tháng 9 dùng tạo dải sai số; tháng 10–12 đánh giá. Nhãn tương lai không vượt ranh giới tập.
- Khi dự báo cuốn chiếu trên test, được sử dụng các giá trị quá khứ đã quan sát tại forecast origin;
  mô hình không được fit lại bằng test, không dùng bụi/thời tiết/ca bệnh tương lai.
- Đã so sánh spline-Poisson GAM có/không có PM2.5, mô hình chỉ dùng exposure và ba baseline lịch sử.
- Mức tăng = cao hơn 10% trung bình 28 ngày trước đó. Đây là định nghĩa thử nghiệm, không phải ngưỡng cảnh báo y tế.
- Dải sai số lấy từ lỗi tuyệt đối trên tháng 9, chưa bảo đảm 90% coverage khi có drift/tự tương quan.

## Model được chọn bằng validation và kết quả test
{md(selected_scores,['horizon_days','model','MAE','RMSE','R2','error_band_coverage','increase_precision','increase_recall'])}

Xem toàn bộ `tables/metrics.csv` để đối chiếu baseline và tác dụng thêm của PM.
Nếu baseline thắng thì phải báo baseline thắng, không gán cải thiện cho GAM hay PM2.5.
Lựa chọn theo validation: {choice_description}. Không xem model có tên GAM là mặc nhiên tốt hơn baseline;
giá trị thêm của PM phải được đối chiếu với mô hình không có PM trên cùng tập đánh giá.

## Ví dụ lịch sử: biết dữ liệu đến cuối 26/12/2013
{md(example,['horizon_days','target_date','model','predicted_visits','recent28day_reference','change_pct','error_band_low','error_band_high','estimated_increase','target'])}

{first} {clear_text}
`target` là số lượt quan sát sau đó, chỉ hiển thị để kiểm tra, không phải đầu vào dự báo.
Không dùng ví dụ này làm cảnh báo cho hôm nay hoặc để suy ra ngày bệnh của một cá nhân.

### Cùng ví dụ nhưng dùng GAM có PM và lịch sử cấp cứu
{md(gam_example,['horizon_days','predicted_visits','change_pct','error_band_low','error_band_high','estimated_increase'])}

Đây là đầu ra model thử nghiệm, không thay thế model đã chọn bằng validation.

## Giới hạn cần ghi khi trình bày
Chỉ có một năm dữ liệu nên thay đổi mùa và các giai đoạn dịch có thể làm mô hình sai mạnh.
Chưa kiểm chứng độ trễ báo cáo thực tế hoặc áp dụng ở thành phố khác. Test 2013 đã được xem ở các bước
nghiên cứu trước, nên đây là benchmark thăm dò, chưa phải đánh giá xác nhận độc lập.
Phân tích lag hồi cứu và dự báo lượt cấp cứu là hai nhiệm vụ khác nhau; notebook này làm nhiệm vụ dự báo.

Nguồn: [{SOURCE_URL}]({SOURCE_URL}) — S1 Database, CC BY, Xu et al. (2016).
Chạy lại: `python scripts/run_son_notebooks.py 11`.
"""
    (output / "reports" / "REAL_HEALTH_FORECAST_REVIEW.md").write_text(
        text, encoding="utf-8"
    )
