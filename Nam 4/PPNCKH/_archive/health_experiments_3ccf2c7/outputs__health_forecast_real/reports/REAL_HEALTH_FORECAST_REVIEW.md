# Thử dự báo lượt cấp cứu hô hấp thật — Bắc Kinh 2013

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
| horizon_days | model | MAE | RMSE | R2 | error_band_coverage | increase_precision | increase_recall |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | LastAvailableCount | 31.78 | 39.72 | 0.12 | 0.95 | 0.57 | 0.50 |
| 2 | LastAvailableCount | 37.13 | 45.52 | 0.05 | 0.98 | 0.43 | 0.38 |
| 3 | LastAvailableCount | 34.05 | 45.12 | 0.24 | 0.89 | 0.57 | 0.47 |
| 4 | LastAvailableCount | 36.70 | 47.47 | 0.30 | 0.87 | 0.50 | 0.41 |
| 5 | LastAvailableCount | 31.59 | 42.98 | 0.50 | 0.84 | 0.64 | 0.50 |

Xem toàn bộ `tables/metrics.csv` để đối chiếu baseline và tác dụng thêm của PM.
Nếu baseline thắng thì phải báo baseline thắng, không gán cải thiện cho GAM hay PM2.5.
Lựa chọn theo validation: +1 ngày: LastAvailableCount; +2 ngày: LastAvailableCount; +3 ngày: LastAvailableCount; +4 ngày: LastAvailableCount; +5 ngày: LastAvailableCount. Không xem model có tên GAM là mặc nhiên tốt hơn baseline;
giá trị thêm của PM phải được đối chiếu với mô hình không có PM trên cùng tập đánh giá.

## Ví dụ lịch sử: biết dữ liệu đến cuối 26/12/2013
| horizon_days | target_date | model | predicted_visits | recent28day_reference | change_pct | error_band_low | error_band_high | estimated_increase | target |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | 2013-12-27 00:00:00 | LastAvailableCount | 375.00 | 302.64 | 23.91 | 301.00 | 449.00 | True | 366.00 |
| 2 | 2013-12-28 00:00:00 | LastAvailableCount | 375.00 | 302.64 | 23.91 | 283.00 | 467.00 | True | 461.00 |
| 3 | 2013-12-29 00:00:00 | LastAvailableCount | 375.00 | 302.64 | 23.91 | 303.00 | 447.00 | True | 480.00 |
| 4 | 2013-12-30 00:00:00 | LastAvailableCount | 375.00 | 302.64 | 23.91 | 308.00 | 442.00 | True | 502.00 |
| 5 | 2013-12-31 00:00:00 | LastAvailableCount | 375.00 | 302.64 | 23.91 | 323.00 | 427.00 | True | 493.00 |

Dự báo vượt mức nền từ horizon +1 ngày; không phải thời điểm khởi phát bệnh. Số lượt cấp cứu gần nhất đã vượt mức nền, nên ví dụ này không xác định được ngày bắt đầu tăng. Chưa có ngày tăng rõ khi xét dải sai số tham khảo.
`target` là số lượt quan sát sau đó, chỉ hiển thị để kiểm tra, không phải đầu vào dự báo.
Không dùng ví dụ này làm cảnh báo cho hôm nay hoặc để suy ra ngày bệnh của một cá nhân.

### Cùng ví dụ nhưng dùng GAM có PM và lịch sử cấp cứu
| horizon_days | predicted_visits | change_pct | error_band_low | error_band_high | estimated_increase |
| --- | --- | --- | --- | --- | --- |
| 1 | 250.21 | -17.33 | 189.65 | 310.76 | False |
| 2 | 253.63 | -16.20 | 174.43 | 332.83 | False |
| 3 | 244.29 | -19.28 | 193.81 | 294.78 | False |
| 4 | 249.64 | -17.51 | 198.72 | 300.57 | False |
| 5 | 226.07 | -25.30 | 180.85 | 271.29 | False |

Đây là đầu ra model thử nghiệm, không thay thế model đã chọn bằng validation.

## Giới hạn cần ghi khi trình bày
Chỉ có một năm dữ liệu nên thay đổi mùa và các giai đoạn dịch có thể làm mô hình sai mạnh.
Chưa kiểm chứng độ trễ báo cáo thực tế hoặc áp dụng ở thành phố khác. Test 2013 đã được xem ở các bước
nghiên cứu trước, nên đây là benchmark thăm dò, chưa phải đánh giá xác nhận độc lập.
Phân tích lag hồi cứu và dự báo lượt cấp cứu là hai nhiệm vụ khác nhau; notebook này làm nhiệm vụ dự báo.

Nguồn: [https://journals.plos.org/plosone/article?id=10.1371/journal.pone.0153099](https://journals.plos.org/plosone/article?id=10.1371/journal.pone.0153099) — S1 Database, CC BY, Xu et al. (2016).
Chạy lại: `python scripts/run_son_notebooks.py 11`.
