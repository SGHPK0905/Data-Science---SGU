# Dự báo lượt cấp cứu ngày mai — bản gọn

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
Model chọn bằng validation: **Recent7Mean**. Không đổi lựa chọn bằng kết quả test.

| candidate | selected_on_validation | MAE | RMSE | R2 | error_band_coverage | increase_precision | increase_recall |
| --- | --- | --- | --- | --- | --- | --- | --- |
| LastAvailable | False | 33.01 | 41.54 | 0.52 | 0.91 | 0.62 | 0.54 |
| Recent7Mean | True | 26.69 | 37.23 | 0.61 | 0.89 | 0.81 | 0.35 |
| WeekdayMean | False | 38.93 | 53.97 | 0.18 | 0.84 | 0.38 | 0.08 |
| Ridge_history_weather_1 | False | 25.26 | 35.82 | 0.64 | 0.91 | 0.74 | 0.54 |
| Ridge_history_weather_PM_1 | False | 26.24 | 37.35 | 0.61 | 0.86 | 0.81 | 0.57 |
| Ridge_weather_PM_only_100 | False | 47.68 | 71.57 | -0.44 | 0.70 | nan | 0.00 |
| GAM_history_weather_10 | False | 29.15 | 38.93 | 0.57 | 0.82 | 0.53 | 0.49 |
| GAM_history_weather_PM_10 | False | 33.38 | 42.99 | 0.48 | 0.78 | 0.39 | 0.41 |
| GAM_weather_PM_only_10 | False | 59.49 | 78.58 | -0.73 | 0.78 | 0.25 | 0.35 |
| ExtraTrees_history_weather_10 | False | 41.12 | 64.59 | -0.17 | 0.77 | 0.75 | 0.08 |
| ExtraTrees_history_weather_PM_10 | False | 42.34 | 65.59 | -0.21 | 0.76 | nan | 0.00 |
| ExtraTrees_weather_PM_only_10 | False | 50.55 | 75.79 | -0.61 | 0.66 | nan | 0.00 |

Các hàng weather_PM_only không dùng lịch sử cấp cứu. Các hàng history_weather_PM và history_weather
cho phép so sánh giá trị thêm của PM; không mặc định PM hoặc mô hình phức tạp sẽ cải thiện.

## Ví dụ dự báo từ cuối 2013-12-31
Dự báo cho **2014-01-01**: khoảng **415 lượt**,
dải sai số lịch sử tham khảo **360–470**; mức nền 28 ngày là **334 lượt**.
Kết luận điểm: **ước tính cao hơn mức nền** (ngưỡng thử nghiệm +10%, không phải ngưỡng y tế).
Số lượt gần nhất đã cao hơn nền: **True**. Nếu đã cao thì không coi ngày mai là ngày bắt đầu tăng.
Đây là ví dụ lịch sử 2013/2014, không phải cảnh báo cho hôm nay.

## Giới hạn và bước tiếp
Một năm dữ liệu không đại diện nhiều mùa/năm và chưa kiểm chứng ở thành phố khác.
Test đã được xem ở thử nghiệm trước; đây là phân tích thăm dò, cần dữ liệu độc lập để xác nhận.
Chưa có xác suất cảnh báo được hiệu chuẩn; dải lỗi tháng 9 có thể thiếu coverage khi phân phối đổi.
Nếu model chưa tốt hơn baseline thì phải báo đúng, không xóa kết quả hoặc chọn lại bằng test.
Sau khi ngày mai đủ ổn trên dữ liệu độc lập mới mở rộng 2–5 ngày; chưa nối với PM dự báo.

Nguồn: [Xu et al. (2016), S1 Database](https://journals.plos.org/plosone/article?id=10.1371/journal.pone.0153099). Giữ ghi công CC BY.
Chạy: `python scripts/run_son_notebooks.py 10`.
