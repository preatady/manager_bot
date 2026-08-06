SmartOps Community Settings / NAP Hotfix v18.1.2

Nguyên nhân log:
content_service.py đọc settings.group_noti nhưng Settings không khai báo field group_noti.
Vì render_content() được dùng chung cho /nap, /help, /support, /orders..., lỗi này làm nhiều command cùng crash.

Fix:
- Thêm group_noti vào Settings và đọc GROUP_NOTI từ .env.
- Content renderer dùng getattr() phòng thủ để một field community bị thiếu không làm toàn bộ bot crash trong tương lai.

Cài:
1. Copy app/config.py và app/services/content_service.py vào đúng project, Replace.
2. Tắt rồi chạy lại run_BOT.bat.
3. Test nút Nạp tiền, /nap, /help, /support, /orders.

Không sửa database, pricing, catalog, provider hoặc UI.
