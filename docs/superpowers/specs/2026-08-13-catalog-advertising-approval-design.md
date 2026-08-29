# Thiết kế đề xuất quảng cáo khi sản phẩm có hàng

**Ngày:** 2026-08-13
**Trạng thái:** Đã duyệt thiết kế hội thoại

## 1. Mục tiêu

Bot tự phát hiện sản phẩm mới hoặc tồn kho tăng từ các nguồn API, tạo một đề xuất quảng cáo để admin xem xét, và chỉ gửi cho khách hàng sau khi admin duyệt. Admin có thể duyệt hoặc từ chối ở cả SmartOps Admin Dashboard và Telegram Manager Bot. Hai giao diện phải dùng chung một trạng thái bền vững để không gửi trùng.

Khách hàng chỉ cần biết sản phẩm đang có hàng. Lượng tăng được lưu cho audit và phần duyệt, nhưng không phải thông tin trọng tâm trong nội dung quảng cáo gửi ra.

## 2. Phạm vi và nguyên tắc

### Trong phạm vi

- Phát hiện sản phẩm mới đang có hàng.
- Phát hiện mọi lần tồn kho tăng, kể cả tăng một đơn vị.
- Gộp nhiều lần tăng liên tiếp của cùng sản phẩm vào một đề xuất đang chờ.
- Duyệt hoặc từ chối từ Dashboard và Manager Bot.
- Kiểm tra lại dữ liệu thật trước khi gửi.
- Gửi nội dung theo ngôn ngữ của từng user và kèm nút mua đúng sản phẩm.
- Ghi lịch sử phát hiện, quyết định, chiến dịch và kết quả gửi từng user.
- Phục hồi an toàn khi server khởi động lại trong lúc gửi.

### Ngoài phạm vi

- Không tự động gửi quảng cáo khi chưa có thao tác duyệt.
- Không thay thế `CatalogService`, hệ thống giá, broadcast thủ công hoặc Manager Bot hiện có.
- Không gửi quảng cáo khi kho giảm, sản phẩm hết hàng, bị tạm dừng hoặc dữ liệu giá không hợp lệ.
- Không tạo hệ thống segment khách hàng mới trong giai đoạn này; chiến dịch dùng tập user hiện có của bot.
- Không thay đổi logic mua hàng, thanh toán hay giao hàng.

## 3. Hiện trạng đã xác minh

Project hiện có các thành phần cần thiết:

- `CatalogService` hợp nhất sản phẩm từ taikhoan.app, CanBoSo và DataMmo.
- Worker trong `price_server.py` làm mới catalog định kỳ.
- SQLite có `bot_product_stock_state` và `bot_product_stock_events` để lưu biến động kho.
- Hàm `record_catalog_stock()` đã có nhưng chưa được nối vào luồng refresh catalog hiện tại.
- Broadcast thủ công đã có hỗ trợ ba ngôn ngữ, nút mua sản phẩm, log chiến dịch và log từng user.
- Rule tự động hiện tại hoạt động theo từng sản phẩm; nó không tự bao phủ sản phẩm mới hoặc toàn catalog.
- SmartOps có trang Marketing và audit log.
- Telegram Manager Bot đã có callback, quyền admin, menu, alert và thao tác broadcast có xác nhận.

Thiết kế mới mở rộng các cấu trúc này. Nó không xây một catalog, bot quản lý hoặc hệ thống gửi tin song song.

### Xử lý đường gửi tự động cũ

`_auto_broadcast_worker()` hiện có thể gửi thẳng khi rule tồn kho thỏa điều kiện. Đường gửi này mâu thuẫn với yêu cầu bắt buộc admin duyệt. Khi workflow mới được bật:

- Worker rule cũ không còn được khởi động và không được phép gọi broadcast trực tiếp.
- Bảng `bot_auto_broadcast_rules` và lịch sử cũ được giữ nguyên để audit, không xóa dữ liệu.
- Pricing Studio ngừng cho phép tạo rule gửi thẳng mới và chỉ dẫn admin sang hàng đợi đề xuất ở Marketing.
- Broadcast thủ công và nút gửi test hiện có vẫn hoạt động vì chúng là thao tác chủ động của admin.
- Không có migration nào tự động gửi hoặc chuyển rule cũ thành chiến dịch.

## 4. Các phương án đã đánh giá

### Phương án A: Mở rộng rule tự động theo từng sản phẩm

Ưu điểm là sửa ít code. Nhược điểm là phải tạo rule cho từng sản phẩm, không xử lý tự nhiên sản phẩm mới và khó đồng bộ trạng thái duyệt hai nơi. Không chọn.

### Phương án B: Hàng đợi đề xuất quảng cáo dùng chung

Mỗi biến động hợp lệ tạo hoặc cập nhật một đề xuất bền vững trong SQLite. Dashboard, Manager Bot và worker gửi cùng thao tác trên đề xuất đó. Phương án này chống gửi trùng, theo dõi được trạng thái và phù hợp với cấu trúc SmartOps hiện tại. Đây là phương án được chọn.

### Phương án C: Bản tin tổng hợp theo lịch

Ít thông báo quản trị hơn nhưng chậm, không phản ánh đúng thời điểm hàng vừa về và làm nút mua từng sản phẩm kém trực tiếp. Không chọn.

## 5. Kiến trúc

Luồng chính gồm bốn phần nhỏ, mỗi phần có một trách nhiệm:

1. **Catalog observation:** sau một lần refresh nguồn thành công, ghi snapshot kho của những sản phẩm thực sự nhận được.
2. **Proposal service:** so sánh snapshot, tạo hoặc cập nhật đề xuất, áp dụng debounce và điều kiện an toàn.
3. **Approval surfaces:** Dashboard và Manager Bot đọc/ghi cùng đề xuất.
4. **Delivery worker:** nhận đề xuất đã duyệt, kiểm tra lại catalog và gửi có khả năng tiếp tục sau restart.

`CatalogService` vẫn chịu trách nhiệm lấy và chuẩn hóa catalog. Dịch vụ đề xuất chỉ nhận danh sách normalized products sau khi refresh hoàn tất; nó không gọi trực tiếp từng provider.

## 6. Mô hình dữ liệu

Thêm bảng `bot_ad_proposals`:

| Cột | Ý nghĩa |
|---|---|
| `id` | ID đề xuất tăng dần |
| `product_id` | ID sản phẩm chuẩn hóa |
| `product_name` | Tên mới nhất để hiển thị |
| `provider` | Mã nguồn hàng chuẩn hóa |
| `provider_label` | Nhãn nguồn hàng để hiển thị |
| `event_type` | `new_product`, `restock` hoặc `stock_increase` |
| `previous_stock` | Kho tại đầu chuỗi biến động |
| `current_stock` | Kho mới nhất |
| `total_delta` | Tổng lượng tăng trong đề xuất |
| `effective_vnd` | Giá bán snapshot gần nhất |
| `status` | Trạng thái trong state machine |
| `ready_at` | Thời điểm hết debounce và được báo admin |
| `expires_at` | Hạn đề xuất, làm mới khi kho tiếp tục tăng |
| `manager_chat_id` | Chat đã nhận thông báo duyệt, nếu có |
| `manager_message_id` | Tin nhắn cần chỉnh sửa, nếu có |
| `manager_notified_at` | Lần đồng bộ nội dung Manager Bot gần nhất |
| `broadcast_id` | Chiến dịch broadcast gắn với đề xuất |
| `approved_at` | Thời điểm duyệt |
| `approved_via` | `dashboard` hoặc `manager_bot` |
| `rejected_at` | Thời điểm từ chối |
| `rejected_via` | Nơi từ chối |
| `cancel_reason` | Lý do tự hủy hoặc lỗi điều kiện |
| `sending_started_at` | Mốc lease phục hồi worker |
| `attempt_count` | Số lần worker đã thử chiến dịch |
| `next_attempt_at` | Thời điểm được phép thử lại sau backoff |
| `last_error` | Lỗi chiến dịch gần nhất đã rút gọn |
| `created_at` | Thời điểm phát hiện đầu tiên |
| `updated_at` | Thời điểm dữ liệu thay đổi gần nhất |

Ràng buộc quan trọng:

- Chỉ một đề xuất mở cho mỗi sản phẩm. Trạng thái mở gồm `pending`, `approved` và `sending`; SQLite áp dụng partial unique index trên `product_id` với ba trạng thái này.
- Index theo `status`, `ready_at`, `expires_at` để worker và Dashboard truy vấn nhanh.
- ID proposal được dùng trực tiếp trong callback Manager Bot; quyết định cuối cùng luôn được kiểm tra lại trong database, không dựa vào action token chỉ nằm trong RAM.

Để phục hồi gửi mà không lặp user, thêm bảng `bot_ad_proposal_targets`:

| Cột | Ý nghĩa |
|---|---|
| `proposal_id` | Đề xuất/chiến dịch |
| `telegram_id` | User nhận tin |
| `language_code` | Ngôn ngữ tại lúc xếp hàng |
| `status` | `queued`, `sending`, `sent`, `failed` |
| `attempt_count` | Số lần thử |
| `error_text` | Lỗi gần nhất |
| `sent_at` | Thời điểm gửi thành công |
| `updated_at` | Thời điểm cập nhật |

Khóa chính ghép `(proposal_id, telegram_id)` bảo đảm một user không được xếp hai lần cho cùng đề xuất. Log broadcast hiện có vẫn được ghi để trang Marketing và báo cáo cũ tiếp tục hoạt động.

Thêm bảng nhỏ `bot_ad_provider_baselines` để tách baseline quảng cáo khỏi bảng stock lịch sử đã có dữ liệu:

| Cột | Ý nghĩa |
|---|---|
| `provider` | Mã nguồn hàng, khóa chính |
| `baseline_completed_at` | Lần đầu nguồn trả catalog khỏe, không tạo proposal |
| `last_success_at` | Lần quan sát khỏe gần nhất |

Baseline được quản lý theo từng provider. Chỉ đánh dấu baseline khi provider báo `ok` và trả ít nhất một sản phẩm; response lỗi hoặc rỗng không được dùng để kết luận nguồn đã sẵn sàng.

## 7. Phát hiện biến động

Sau khi `CatalogService.get_products(force_refresh=True)` trả về ít nhất một catalog hợp lệ:

1. Chỉ xét sản phẩm có ID chuẩn hóa.
2. Chỉ quan sát sản phẩm thuộc provider đang báo `ok`; không suy luận sản phẩm biến mất khỏi response là hết hàng.
3. Với mỗi provider chưa có `bot_ad_provider_baselines`, lần response khỏe và không rỗng đầu tiên chỉ cập nhật stock state rồi đánh dấu baseline, tuyệt đối không tạo đề xuất. Quy tắc này vẫn đúng nếu bảng stock lịch sử đã có dữ liệu từ phiên bản cũ.
4. Với provider đã baseline, nếu sản phẩm chưa có state:
   - Kho lớn hơn 0: tạo `new_product`.
   - Kho bằng 0: chỉ lưu state, chưa quảng cáo.
5. Nếu kho mới lớn hơn kho cũ:
   - Kho cũ bằng 0: sự kiện `restock`.
   - Kho cũ lớn hơn 0: sự kiện `stock_increase`.
6. Nếu đã có proposal `pending`, cập nhật `current_stock`, `effective_vnd`, `total_delta`, `updated_at`, đặt lại `ready_at = now + 5 phút` và `expires_at = now + 24 giờ`.
7. Nếu proposal cùng sản phẩm đang `approved` hoặc `sending`, lần tăng tiếp theo cập nhật snapshot kho/giá và `total_delta` trên chính proposal đó, không tạo proposal cạnh tranh và không yêu cầu duyệt lại.
8. Nếu proposal gần nhất đã kết thúc, tạo proposal mới. Riêng proposal `failed` cũ không được admin retry nếu proposal mới đã mở.
9. Kho giữ nguyên hoặc giảm chỉ cập nhật stock state; không tạo quảng cáo. Nếu kho về 0 hoặc product bị pause, chuyển proposal `pending`/`approved`/`sending` sang `cancelled`; delivery phải kiểm tra trạng thái giữa các target và dừng phần còn lại.

Mọi lần tăng đều được ghi nhận. Không dùng ngưỡng số lượng hoặc phần trăm.

## 8. Debounce và vòng đời đề xuất

State machine:

```text
pending -> approved -> sending -> sent
   |           |          |
   |           |          +-> failed
   |           +-> cancelled
   +-> rejected
   +-> cancelled
   +-> expired
```

- `pending`: đang gộp biến động hoặc chờ admin.
- `approved`: admin đã duyệt; worker sẽ nhận.
- `sending`: worker đã claim nguyên tử.
- `sent`: đã hoàn tất duyệt gửi; có thể có một số target `failed`.
- `rejected`: admin bỏ qua đề xuất hiện tại.
- `cancelled`: dữ liệu không còn hợp lệ, ví dụ hết hàng hoặc tạm dừng.
- `expired`: không được xử lý trong 24 giờ.
- `failed`: lỗi hệ thống đã hết số lần retry tự động; chỉ admin có thể đưa về `approved`, và chỉ khi cùng sản phẩm không có proposal mở khác.

Nhiều lần tăng trong cửa sổ 5 phút chỉ cập nhật một proposal. Manager Bot chỉ thông báo khi `ready_at` tới hạn. Nếu proposal đã được thông báo và sau đó tiếp tục thay đổi, Manager Bot chỉnh sửa tin cũ thay vì tạo thêm tin.

## 9. Dashboard approval

Trang `/admin/marketing` được mở rộng bằng khu vực “Đề xuất đang chờ”:

- Số đề xuất pending.
- Tên sản phẩm, nguồn, giá, kho hiện tại và loại biến động.
- Thời điểm phát hiện đầu tiên và cập nhật cuối.
- Bản xem trước tiếng Việt.
- Nút `Duyệt gửi` và `Bỏ qua`.

POST duyệt và từ chối đi qua middleware đăng nhập/same-origin hiện có. Route không tự gửi trong request. Duyệt chỉ thực hiện compare-and-swap `pending -> approved`, ghi `approved_via=dashboard` và audit. Nếu trạng thái đã đổi, route trả trạng thái mới thay vì thực hiện lại.

Dashboard hiển thị thêm lịch sử gần đây: sent, rejected, cancelled, expired và failed.

## 10. Telegram Manager Bot approval

Manager Bot có thêm:

- Badge/số lượng `Quảng cáo chờ duyệt` trong menu.
- Tin đề xuất sau khi hết debounce.
- Nút `Duyệt gửi`, `Bỏ qua` và `Làm mới`.
- Lệnh/menu xem danh sách đề xuất đang chờ.

Callback sử dụng proposal ID bền vững, ví dụ `mgr:ad:approve:123`. Handler tiếp tục kiểm tra chat ID đúng admin như cấu trúc hiện tại, sau đó compare-and-swap trạng thái trong SQLite.

Nếu đề xuất đã được xử lý từ Dashboard, Manager Bot sửa tin thành trạng thái cuối và bỏ nút thao tác. Nếu Manager Bot chưa cấu hình, bị tắt hoặc Telegram lỗi, proposal vẫn tồn tại trên Dashboard; lỗi thông báo quản trị không làm mất đề xuất.

## 11. Kiểm tra lại trước khi gửi

Khi worker nhận proposal `approved`, nó phải làm mới catalog và tìm đúng `product_id`:

- Không tìm thấy và provider tương ứng đang báo lỗi: giữ `approved`, ghi `last_error`, tăng `attempt_count`, đặt `next_attempt_at` theo backoff và thử sau; không kết luận hết hàng.
- Sản phẩm tồn tại nhưng kho bằng 0: `cancelled` với lý do `out_of_stock`.
- Sản phẩm bị pause/ẩn khỏi bot: `cancelled` với lý do `not_sellable`.
- Giá bán nhỏ hơn hoặc bằng 0: `cancelled` với lý do `invalid_price`.
- Dữ liệu hợp lệ: cập nhật tên, giá và kho mới nhất rồi chuyển nguyên tử sang `sending`.

Nội dung gửi luôn lấy từ dữ liệu xác minh ở thời điểm gửi, không dùng mù quáng snapshot lúc phát hiện.

## 12. Nội dung gửi khách hàng

Nội dung được localize theo `preferred_language` của user. Bản tiếng Việt mặc định:

```text
🔔 THÔNG BÁO CÓ HÀNG MỚI 🔔

✨ {Tên sản phẩm}
💵 Giá hiện tại: {Giá bán}
✅ Sản phẩm đang có hàng

🛒 Chọn Mua ngay để xem và đặt hàng.
```

Tin nhắn có inline keyboard:

```text
🛒 Mua ngay • {Giá bán}
```

Callback tiếp tục dùng token sản phẩm và route `pd:` hiện có. Tên sản phẩm được xử lý như plain text hoặc escape đúng parse mode để dữ liệu từ provider không thể phá nội dung Telegram.

Không đưa `total_delta` vào nội dung khách hàng. Thông tin này chỉ xuất hiện trong Dashboard, Manager Bot và audit.

## 13. Delivery worker và idempotency

Worker quảng cáo chạy riêng trong vòng đời `price_server.py`:

1. Lấy một proposal `approved` có `next_attempt_at` đã tới hạn. `failed` không được worker tự claim.
2. Kiểm tra catalog và claim `sending` bằng update có điều kiện.
3. Tạo hoặc tái sử dụng `broadcast_id`.
4. Snapshot danh sách user vào `bot_ad_proposal_targets` bằng insert-ignore.
5. Chỉ gửi target chưa có trạng thái `sent`.
6. Ghi đồng thời target proposal và broadcast target hiện có.
7. Hoàn thành proposal thành `sent` khi không còn target queued/sending.

Nếu process dừng giữa chiến dịch, target đã `sent` được bỏ qua. Target ở `sending` quá lease được trả về `queued`. Worker chỉ xử lý một proposal tại một thời điểm để tôn trọng giới hạn Telegram và không cạnh tranh với broadcast khác.

Không retry vô hạn:

- Lỗi user cụ thể retry tối đa ba lần rồi đánh dấu target `failed`.
- Lỗi toàn cục như token hoặc mạng đưa proposal từ `sending` về `approved` với backoff `1, 5, 15, 30, 60` phút trong năm lần đầu. Sau lần thứ năm mới chuyển sang `failed`; chỉ thao tác retry có chủ đích của admin mới đưa proposal về `approved`.
- Admin retry phải dùng transaction/CAS và từ chối nếu cùng `product_id` đã có proposal `pending`, `approved` hoặc `sending`; quy tắc này ngăn hai chiến dịch cùng sản phẩm chạy song song.
- User block bot không làm thất bại toàn chiến dịch.

## 14. Audit và quan sát vận hành

Ghi audit cho các sự kiện:

- `advertising.proposal_created`
- `advertising.proposal_updated`
- `advertising.proposal_approved`
- `advertising.proposal_rejected`
- `advertising.proposal_cancelled`
- `advertising.delivery_started`
- `advertising.delivery_completed`
- `advertising.delivery_failed`

Marketing overview hiển thị số pending, đang gửi, hoàn tất và lỗi. Không ghi token Telegram, API key hoặc payload chứa secret vào log.

## 15. Xử lý lỗi và điều kiện biên

- Provider lỗi hoặc response rỗng không được tạo biến động giả.
- Product rename không tạo sản phẩm mới nếu `product_id` giữ nguyên; proposal pending cập nhật tên mới.
- Nhiều lần refresh đồng thời được bảo vệ bằng lock catalog hiện có và transaction SQLite.
- Hai thao tác duyệt đồng thời chỉ một thao tác thắng compare-and-swap.
- Duyệt proposal hết hạn trả trạng thái `expired`, không gửi.
- Kho tăng sau một proposal `rejected`, `cancelled`, `expired` hoặc `sent` sẽ tạo proposal mới.
- Kho giảm trong lúc pending cập nhật state. Nếu về 0, proposal chuyển `cancelled`; nếu vẫn lớn hơn 0, proposal vẫn pending và hiển thị kho mới nhất.
- Khi Manager Bot tắt alerts, proposal không gửi Telegram nhưng Dashboard vẫn hoạt động.

## 16. Kiểm thử

### Unit tests

- Baseline catalog đầu tiên không tạo proposal.
- New product có hàng tạo proposal; new product hết hàng không tạo.
- `0 -> dương` tạo `restock`.
- Mọi mức tăng dương tạo hoặc cập nhật proposal.
- Tăng liên tiếp gộp đúng delta và đặt lại debounce/expiry.
- Giảm hoặc giữ nguyên không tạo proposal.
- Rename giữ cùng proposal theo product ID.
- Compare-and-swap approve/reject chỉ thành công một lần.
- Validation hủy proposal khi hết hàng, pause hoặc giá không hợp lệ.
- Message renderer tạo đúng ba ngôn ngữ và callback sản phẩm.

### Integration tests

- Catalog refresh ghi state và proposal nhưng provider lỗi không tạo biến động giả.
- Dashboard và Manager Bot cùng phản ánh một proposal.
- Duyệt từ Dashboard làm callback Telegram hết hiệu lực và ngược lại.
- Worker tạo target đúng một lần cho mỗi user.
- Restart giữa chiến dịch bỏ qua target đã sent và tiếp tục target còn lại.
- Broadcast log và audit log phản ánh đúng số sent/failed.

### Acceptance tests

- Mô phỏng sản phẩm cũ tăng kho nhiều lần trong 5 phút: chỉ một đề xuất với dữ liệu cuối.
- Mô phỏng sản phẩm mới: không gửi khách trước khi duyệt.
- Duyệt ở một trong hai giao diện: khách nhận đúng một tin và nút mua mở đúng sản phẩm.
- Làm kho về 0 trước khi duyệt: proposal tự hủy và không user nào nhận tin.

## 17. Migration và rollout

1. Migration chỉ tạo bảng/index mới; không xóa hoặc đổi dữ liệu catalog/broadcast cũ.
2. Khi feature chạy lần đầu, mỗi provider phải hoàn thành một response khỏe, không rỗng để tạo baseline riêng; dữ liệu stock cũ không được dùng để bỏ qua bước này.
3. Provider lỗi/rỗng không được baseline. Khi nguồn hồi phục, response khỏe đầu tiên chỉ tạo baseline; từ lần khỏe tiếp theo, sản phẩm ID chưa từng thấy mới được coi là sản phẩm mới.
4. Triển khai mặc định ở chế độ tạo proposal nhưng không tự gửi; đây là hành vi cốt lõi, không có cờ bypass approval.
5. Kiểm thử với admin/test user trước, không phát chiến dịch thật trong quá trình phát triển.
6. Sau khi xác minh Dashboard và Manager Bot, mới cho worker xử lý proposal được admin duyệt.

## 18. Khu vực code dự kiến tác động

- `app/database.py`: schema và repository cấp thấp cho proposal/targets.
- `app/services/catalog_service.py`: gọi observer sau refresh thành công, không đổi normalization/provider logic.
- Dịch vụ mới nhỏ trong `app/services/`: đánh giá proposal, state transition, renderer và delivery orchestration.
- `price_server.py`: lifecycle worker và route duyệt Dashboard, tái sử dụng broadcast primitives.
- `app/admin/repository.py`: query overview/proposal cho SmartOps.
- `app/admin/routes.py`: route Marketing duyệt/từ chối.
- `templates/admin/marketing.html`: danh sách, preview và thao tác proposal.
- `templates/prices.html`: gỡ khả năng bật đường gửi tự động cũ, giữ broadcast/test thủ công và dẫn tới Marketing.
- `app/services/manager_bot_service.py`: menu, notification và callback proposal.
- Test mới tách theo proposal service, repository, route và worker recovery.

Không chỉnh sửa các service mua hàng, thanh toán, provider API hoặc cấu trúc catalog ngoài điểm hook sau refresh.

## 19. Tiêu chí hoàn thành

- Không có quảng cáo nào được gửi nếu proposal chưa được admin duyệt.
- Worker auto-broadcast cũ không còn đường gửi trực tiếp sau rollout.
- Mọi lần tăng kho được ghi nhận và cập nhật proposal hiện hành.
- Dashboard và Manager Bot không thể gửi trùng cùng proposal.
- Dữ liệu được xác minh lại ngay trước khi gửi.
- Restart không gửi lại cho user đã nhận thành công.
- Provider lỗi không tạo hàng mới/restock giả.
- Các test unit, integration và acceptance liên quan đều pass.
- Các thay đổi ngoài phạm vi không bị sửa hoặc tái thiết.
