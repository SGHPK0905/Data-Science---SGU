# Thử nghiệm GAM và phân tích LOCO

## Phạm vi đã chạy

- 20 seed × 3 cấu hình time spline × 3 kịch bản synthetic.
- Time spline df/năm: [5, 7, 9]; cùng 1422 ngày đủ dữ liệu để so sánh.
- Joint lag0+lag1; giữ generator Poisson và exposure quan sát cố định như baseline.
- Diagnostics riêng seed 42; đọc predictions LOCO đã lưu để phân tích sai số, không huấn luyện/chọn lại model bằng test.
- Baseline trong `outputs/son_baseline` được giữ nguyên. Kết quả thử ở `outputs/son_sensitivity`.

## GAM: kết quả và cách diễn giải

Kịch bản lag01 có RR trung bình gần RR giả định 1.0195 (lag0) và 1.0131 (lag1),
ít thay đổi giữa các cấu hình spline đang thử. Đây là kiểm tra recovery trên dữ liệu mô phỏng,
không phải ước lượng nguy cơ sức khỏe Bắc Kinh.

| time_df_per_year | term | true_RR | mean_RR | sd_RR | coverage | coverage_mc_low | coverage_mc_high |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 5 | pm25_lag0 | 1.01950 | 1.01952 | 0.00084 | 0.95000 | 0.76386 | 0.99112 |
| 5 | pm25_lag1 | 1.01310 | 1.01311 | 0.00082 | 0.90000 | 0.69896 | 0.97213 |
| 7 | pm25_lag0 | 1.01950 | 1.01951 | 0.00087 | 0.95000 | 0.76386 | 0.99112 |
| 7 | pm25_lag1 | 1.01310 | 1.01308 | 0.00087 | 0.90000 | 0.69896 | 0.97213 |
| 9 | pm25_lag0 | 1.01950 | 1.01951 | 0.00087 | 0.95000 | 0.76386 | 0.99112 |
| 9 | pm25_lag1 | 1.01310 | 1.01308 | 0.00090 | 0.85000 | 0.63958 | 0.94763 |

Coverage thực nghiệm trên tất cả nhóm Poisson nằm trong khoảng 85%–100%.
Coverage là tỷ lệ CI chứa tham số mô phỏng thật; không phải độ chính xác dự báo.
Các cột coverage_mc_low/high là khoảng Wilson thể hiện bất định Monte Carlo do số seed nhỏ.
Không chọn cấu hình spline vì p-value hoặc coverage nhìn đẹp nhất. Cần mở rộng seed trước khi đánh giá calibration cuối.

Diagnostics seed 42 có Pearson dispersion 0.917–1.038.
ACF giữ vị trí ngày thiếu trên lịch, không nén các ngày lại gần nhau.
Ljung–Box chỉ tính trên đoạn residual liên tục dài nhất (152 ngày);
p-value nhỏ nhất trong lượt kiểm tra là 0.079.
Chưa thấy tín hiệu tự tương quan rõ theo kiểm tra thăm dò này, nhưng không đủ để kết luận residual độc lập trên toàn kỳ.
P-value chưa được hiệu chỉnh cho nhiều kiểm định và chưa được hiệu chuẩn riêng cho spline-GLM.

Chưa thử generator Negative Binomial/overdispersion, ca bệnh tự tương quan, thay baseline số ca hoặc cường độ effect.
Không dùng kết quả Poisson pilot để khẳng định mô hình bền với các tình huống đó.

## LOCO: thành phố nào tốt/xấu hơn Persistence?

RMSE_improvement_pct = 100 × (RMSE_Persistence − RMSE_ExtraTrees) / RMSE_Persistence.
Số dương là ET tốt hơn, số âm là ET kém hơn. So sánh dùng đúng cùng quan sát test cho hai model.

| city | horizon_hours | RMSE_ExtraTrees | RMSE_Persistence | RMSE_improvement_pct |
| --- | --- | --- | --- | --- |
| beijing | 1 | 33.99801 | 22.62173 | -50.28918 |
| beijing | 24 | 89.08042 | 97.56061 | 8.69223 |
| chengdu | 1 | 14.18417 | 14.20792 | 0.16714 |
| chengdu | 24 | 44.24720 | 43.27047 | -2.25727 |
| guangzhou | 1 | 11.16977 | 11.58363 | 3.57279 |
| guangzhou | 24 | 31.68804 | 32.02928 | 1.06542 |
| shanghai | 1 | 10.77993 | 11.10983 | 2.96945 |
| shanghai | 24 | 42.90110 | 43.44209 | 1.24531 |
| shenyang | 1 | 25.36466 | 24.13596 | -5.09075 |
| shenyang | 24 | 64.98509 | 75.78511 | 14.25085 |

Ở t+1, Bắc Kinh và Shenyang là hai fold cần ưu tiên rà soát. Ở t+24, Chengdu vẫn thua Persistence.
Các kết quả này là mô tả trên test đã mở, không phải bằng chứng về chênh lệch có ý nghĩa thống kê;
mọi cải tiến model tiếp theo cần quyết định trên validation và đánh giá bằng holdout mới nếu cần kết luận xác nhận.

### Vùng ô nhiễm cao

Ngưỡng P95 được tính từ train của 4 thành phố nguồn trong từng fold/horizon, không tính từ city test.
Vì vậy ngưỡng và số mẫu khác nhau giữa các thành phố; một số nhóm peak có rất ít mẫu.
Sai số tổng thể tốt hơn chưa có nghĩa là model bắt tốt đỉnh ô nhiễm.

| city | horizon_hours | train_p95_threshold | n | RMSE | bias | underprediction_rate |
| --- | --- | --- | --- | --- | --- | --- |
| beijing | 1 | 152.00000 | 3011 | 72.42566 | -35.77375 | 0.80339 |
| beijing | 24 | 149.00000 | 3125 | 185.01480 | -160.66307 | 1.00000 |
| chengdu | 1 | 239.00000 | 248 | 40.41522 | -10.06592 | 0.60484 |
| chengdu | 24 | 237.00000 | 272 | 175.32818 | -164.83657 | 1.00000 |
| guangzhou | 1 | 247.00000 | 9 | 174.11496 | -123.71324 | 0.88889 |
| guangzhou | 24 | 245.00000 | 12 | 252.13412 | -237.68316 | 1.00000 |
| shanghai | 1 | 249.00000 | 35 | 58.29843 | -29.58616 | 0.91429 |
| shanghai | 24 | 248.00000 | 37 | 187.03924 | -183.13572 | 1.00000 |
| shenyang | 1 | 235.00000 | 530 | 93.79252 | -39.76187 | 0.72830 |
| shenyang | 24 | 233.00000 | 542 | 231.29504 | -198.15327 | 0.99077 |

Bias = predicted − actual; bias âm và underprediction_rate cao cho thấy dự báo thấp.
Cần chú ý khả năng làm phẳng đỉnh ở t+24, đặc biệt trước khi đưa ra nhận định về cảnh báo sớm.
Chưa có đánh giá phân loại/cảnh báo y tế hoặc tối ưu ngưỡng cảnh báo.

### Lúc thiếu PM2.5 hiện tại

Nhóm này chỉ có 61–163 quan sát/city/horizon,
chiếm 0.36%–1.03% mẫu test được đánh giá.
Persistence ở đây dùng median train, nên đây là so sánh với baseline có cơ chế fallback cụ thể.
Tỷ lệ thiếu của toàn raw 2010–2015 không đồng nhất với tỷ lệ thiếu trên test đã lọc target.
Không kết luận missingness gây ra chênh lệch model chỉ từ các bảng mô tả.

## Việc cần thống nhất với nhóm trước khi đóng phần Sơn

1. **Chương 3 / Exp 3:** báo cáo hiện còn kịch bản cũ baseline 25, Negative Binomial alpha 0.05,
   trọng số lag0–5; notebook hiện dùng baseline 30, Poisson, tác động thật lag0+1 và scan lag0–7.
   Nhóm phải chọn thiết kế cuối rồi đồng bộ cả code và báo cáo. Pilot này chưa hoàn thành các sensitivity của kịch bản NB cũ.
2. **Exp 2 / RQ2:** GAM PM2.5 với smooth khí tượng/thời gian chưa được thực hiện bởi notebook 07/10.
   GAM sức khỏe mô phỏng không thay thế thí nghiệm đó. Cần triển khai riêng hoặc được nhóm thống nhất chỉnh phạm vi.
3. **Split:** mô tả 70/15/15 trong nháp cần đồng bộ với split thực 2010–12 / 2013 / 2014;
   LOCO dùng 2014–15 tại city giữ lại. Không ghi test chưa mở vì baseline đã được đánh giá.
4. **Hiếu:** còn tuning/ablation và Linear Regression theo Exp 4; dùng validation để quyết định thay đổi.
5. **Phương:** xác nhận data dictionary, bộ feature, coverage và chính sách missing dùng chung.
6. **Tiến/Quân:** lấy bảng/hình được duyệt để viết phương pháp/kết quả; giữ nhãn synthetic và các giới hạn trên.

## Chạy lại

Từ Project: `python scripts/run_son_notebooks.py 10`.
Cần đã có output daily exposure của notebook 06, dữ liệu chuẩn hóa của 08 và predictions của 09.
Các tham số seed/spline ở cell gọi hàm trong notebook 10.

Tài liệu phương pháp: [ACF và missing](https://www.statsmodels.org/stable/generated/statsmodels.tsa.stattools.acf.html),
[Ljung–Box](https://www.statsmodels.org/stable/generated/statsmodels.stats.diagnostic.acorr_ljungbox.html).
